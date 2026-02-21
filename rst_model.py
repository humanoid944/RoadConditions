import asyncio
import json
import logging
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import httpx
    from pydantic import BaseModel, Field, ValidationError
except ImportError as e:
    # Fail-Fast: Catching import errors explicitly to adhere to strict validation
    print(f"FATAL: Missing required dependency: {e}")
    sys.exit(1)

# =======================================================================
# CONFIGURATION & STATIC GLOBALS
# =======================================================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s - [%(levelname)s] %(message)s")
logger = logging.getLogger("RstModel")

STATE_FILE = Path("rst_state.json")
STATE_TMP_FILE = Path("rst_state.json.tmp")

# =======================================================================
# STRICT SCHEMAS (Pydantic models for fail-fast data validation)
# =======================================================================
class ConfigSchema(BaseModel):
    zip_code: str = Field(..., description="Target US zip code")
    target_date: str = Field(..., description="Target date in YYYY-MM-DD format")
    ground_heat_flux_w_m2: float = Field(default=50.0, description="Assumed strongly positive G due to warm weather")
    albedo: float = Field(default=0.15, description="Asphalt albedo")

class ZipLocation(BaseModel):
    post_code: str = Field(alias="post code")
    country: str
    places: list[Dict[str, Any]]

    def get_lat_lon(self) -> tuple[float, float]:
        if not self.places:
            raise ValueError("No places found for this zip code")
        place = self.places[0]
        return float(place["latitude"]), float(place["longitude"])

class WeatherCurrentDay(BaseModel):
    temperature_2m: float
    precipitation: float
    cloud_cover: float
    shortwave_radiation: float

class WeatherHourly(BaseModel):
    time: list[str]
    temperature_2m: list[Optional[float]]
    precipitation: list[Optional[float]]
    cloud_cover: list[Optional[float]]
    shortwave_radiation: list[Optional[float]]

class OpenMeteoResponse(BaseModel):
    latitude: float
    longitude: float
    hourly: WeatherHourly

class RstState(BaseModel):
    last_run: Optional[str] = None
    historical_runs: Dict[str, Any] = Field(default_factory=dict)

# =======================================================================
# ATOMIC FILE OPERATIONS (Strict Adherence to Error Handling Directives)
# =======================================================================
def atomic_state_update(zip_code: str, prediction_result: dict) -> None:
    """
    Safely update local state using the Atomic Write Sequence.
    Prohibits direct overwrites and guarantees data integrity.
    """
    # 1. READ: Load the existing file content into memory.
    state_data = {}
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state_data = json.load(f)
        except json.JSONDecodeError as e:
            # Prohibit Silent Resets: explicitly crashing.
            logger.error(f"Failed to decode {STATE_FILE}. File is corrupted.")
            raise e
        except PermissionError as e:
            logger.error(f"Permission denied reading {STATE_FILE}.")
            raise e
        except OSError as e:
            logger.error(f"OS Error while reading {STATE_FILE}.")
            raise e
    else:
        # FileNotFoundError is the ONLY exception permitted to trigger fresh initialization
        logger.info(f"[{STATE_FILE}] not found. Initializing a fresh state.")

    # Validate state data schema
    try:
        current_state = RstState(**state_data)
    except ValidationError as e:
        logger.error(f"State validation failed in {STATE_FILE}.")
        raise e

    # 2. MERGE: Append or update the specific keys/records without altering existing entries.
    current_state.last_run = zip_code
    current_state.historical_runs[zip_code] = prediction_result

    # 3. TEMP WRITE: Write the full, merged content to a temporary file.
    try:
        with open(STATE_TMP_FILE, "w", encoding="utf-8") as f:
            f.write(current_state.model_dump_json(indent=4))
    except PermissionError as e:
        logger.error(f"Permission denied writing to temp file {STATE_TMP_FILE}.")
        raise e
    except OSError as e:
        logger.error(f"Failed writing to temp file {STATE_TMP_FILE}.")
        raise e

    # 4. SWAP: Only after successful write verification, replace the original file.
    try:
        # os.replace is an atomic operation
        os.replace(STATE_TMP_FILE, STATE_FILE)
    except PermissionError as e:
        logger.error(f"Permission denied renaming {STATE_TMP_FILE} to {STATE_FILE}.")
        raise e
    except OSError as e:
        logger.error(f"Failed atomic swap from {STATE_TMP_FILE} to {STATE_FILE}.")
        raise e
    
    logger.info("Local state persistently updated via atomic write sequence.")

# =======================================================================
# CORE LOGIC & MATHEMATICAL MODEL
# =======================================================================
def calculate_energy_balance(weather: WeatherCurrentDay, config: ConfigSchema) -> dict:
    """
    Evaluates the thermal energy balance of the pavement:
    Rn + H + Le + G + Qp = 0
    """
    # 1. Rn: Net Radiation (W/m^2)
    # Incoming shortwave minus reflected (albedo). Plus net longwave estimation.
    sw_absorbed = weather.shortwave_radiation * (1 - config.albedo)
    lw_net = -50.0 * (1.0 - weather.cloud_cover / 100.0)
    rn = sw_absorbed + lw_net
    
    # 2. H: Sensible Heat Flux (W/m^2)
    # Effect of air temperature. Assuming surface is at 0 degrees C (melting threshold).
    h_c = 10.0  # Convection coefficient W/(m^2 K)
    h = h_c * (weather.temperature_2m - 0.0)
    
    # 3. Le: Latent Heat Flux (W/m^2)
    # Evaporative cooling. Simplified as a constant small negative value.
    le = -10.0
    
    # 4. G: Ground Heat Flux (W/m^2)
    # Heat rising from subsurface (strongly positive initialized value specified).
    g = config.ground_heat_flux_w_m2
    
    # 5. Qp: Heat from Precipitation (W/m^2)
    # Cooling effect of falling snow. Latent heat of fusion = 334,000 J/kg.
    # 1 mm/h precipitation = 1 kg / (m^2 * h). We convert to W/m^2 (J / (s * m^2)).
    qp = -(weather.precipitation * 334000.0) / 3600.0
    
    # Net Energy = Rn + H + Le + G + Qp
    net_energy = rn + h + le + g + qp
    
    # Prediction: Does cooling from snow overpower ground heat flux?
    qp_overpowers_g = abs(qp) > g
    
    # Output Prediction Flag
    snow_will_stick = False
    if weather.precipitation > 0 and net_energy < 0 and weather.temperature_2m <= 2.0:
        snow_will_stick = True
    elif qp_overpowers_g and weather.temperature_2m <= 0.0:
        snow_will_stick = True

    return {
        "Rn": round(rn, 2),
        "H": round(h, 2),
        "Le": round(le, 2),
        "G": round(g, 2),
        "Qp": round(qp, 2),
        "Net_Energy": round(net_energy, 2),
        "Qp_overpowers_G": qp_overpowers_g,
        "Snow_will_stick": snow_will_stick,
        "Air_Temp_C": round(weather.temperature_2m, 2),
        "Precip_Rate_mm_h": round(weather.precipitation, 2),
        "Target_Date": config.target_date
    }

# =======================================================================
# DATA INGESTION
# =======================================================================
async def fetch_coordinates(zip_code: str) -> tuple[float, float]:
    url = f"http://api.zippopotam.us/us/{zip_code}"
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.get(url, timeout=10.0)
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error(f"HTTPStatusError looking up zip {zip_code}: {e.response.status_code}")
            raise e
        except httpx.RequestError as e:
            logger.error(f"Network RequestError during zip lookup: {e}")
            raise e
            
        try:
            data = resp.json()
            zip_loc = ZipLocation(**data)
            return zip_loc.get_lat_lon()
        except json.JSONDecodeError as e:
            logger.error("Failed to decode JSON from geocoding API.")
            raise e
        except ValidationError as e:
            logger.error(f"Schema validation error on location data: {e}")
            raise e

async def fetch_weather_data(lat: float, lon: float, target_date: str) -> WeatherCurrentDay:
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,precipitation,cloud_cover,shortwave_radiation",
        "timezone": "auto",
        "start_date": target_date,
        "end_date": target_date
    }
    
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.get(url, params=params, timeout=10.0)
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            logger.error(f"HTTPStatusError fetching weather data: {e.response.status_code}")
            raise e
        except httpx.RequestError as e:
            logger.error(f"Network RequestError fetching weather data: {e}")
            raise e
            
        try:
            data = resp.json()
            weather_resp = OpenMeteoResponse(**data)
            h = weather_resp.hourly
            
            temps = [x for x in h.temperature_2m if x is not None]
            precips = [x for x in h.precipitation if x is not None]
            clouds = [x for x in h.cloud_cover if x is not None]
            swrs = [x for x in h.shortwave_radiation if x is not None]
            
            # Fail-fast check
            if not temps:
                raise ValueError(f"No valid temperature data returned for date {target_date}.")
                
            return WeatherCurrentDay(
                temperature_2m=sum(temps) / len(temps),
                precipitation=sum(precips) / len(precips),
                cloud_cover=sum(clouds) / len(clouds),
                shortwave_radiation=sum(swrs) / len(swrs)
            )
        except json.JSONDecodeError as e:
            logger.error("Failed to decode JSON from Open-Meteo API.")
            raise e
        except ValidationError as e:
            logger.error(f"Schema validation error on weather data: {e}")
            raise e
        except ValueError as e:
            logger.error(f"Data extraction error: {e}")
            raise e

# =======================================================================
# MAIN EXECUTION AND STARTUP VALIDATION
# =======================================================================
def startup_validation():
    """
    Fail-Fast execution validation: Ensure critical dependencies and 
    environment states are valid before attempting execution.
    """
    if sys.version_info < (3, 12):
        raise RuntimeError("This script requires Python 3.12+.")
        
    # Validate working directory write permissions for state file updates
    if not os.access(".", os.W_OK):
        raise PermissionError("Process lacks write access in current directory.")

    logger.info("Startup validation passed.")

async def main():
    startup_validation()
    
    print("=== RST Predictive Model ===")
    zip_in = input("Enter a valid US Zip Code: ").strip()
    if not zip_in:
        logger.error("Zip code cannot be empty.")
        sys.exit(1)
        
    today = date.today()
    print("\nSelect the date for the forecast:")
    print("1) Today")
    print("2) Tomorrow")
    print("3) Two days from now")
    print("4) Custom date (MM/DD)")
    choice = input("Enter choice (1-4): ").strip()
    
    if choice == '1':
        target_date_str = today.isoformat()
    elif choice == '2':
        target_date_str = (today + timedelta(days=1)).isoformat()
    elif choice == '3':
        target_date_str = (today + timedelta(days=2)).isoformat()
    elif choice == '4':
        custom = input("Enter date (MM/DD): ").strip()
        try:
            month, day = map(int, custom.split('/'))
            target = date(today.year, month, day)
            target_date_str = target.isoformat()
        except ValueError:
            logger.warning("Invalid format. Defaulting to Today.")
            target_date_str = today.isoformat()
    else:
        logger.warning("Invalid choice. Defaulting to Today.")
        target_date_str = today.isoformat()
        
    try:
        config = ConfigSchema(zip_code=zip_in, target_date=target_date_str)
    except ValidationError as e:
        logger.error(f"Invalid Configuration: {e}")
        sys.exit(1)

    logger.info(f"Looking up coordinates for zip code '{config.zip_code}'...")
    lat, lon = await fetch_coordinates(config.zip_code)
    logger.info(f"Coordinates found: Lat {lat}, Lon {lon}")

    logger.info(f"Fetching meteorological data for {config.target_date}...")
    weather = await fetch_weather_data(lat, lon, config.target_date)
    
    logger.info("Calculating Road Surface Temperature (METRo Energy Balance)...")
    results = calculate_energy_balance(weather, config)
    
    logger.info("Updating local state persistence via Atomic Protocol...")
    atomic_state_update(config.zip_code, results)
    
    # Clean, console-based summary
    print("\n" + "="*50)
    print(" ROAD SURFACE TEMPERATURE (RST) - ENERGY BALANCE")
    print("="*50)
    print(f" Zip Code:            {config.zip_code}")
    print(f" Target Date:         {config.target_date}")
    print(f" Air Temperature:     {results['Air_Temp_C']} °C")
    print(f" Precipitation Rate:  {results['Precip_Rate_mm_h']} mm/h")
    print("-" * 50)
    print(" FLUX COMPONENTS (W/m²):")
    print(f"  Rn (Net Radiation) : {results['Rn']:>8.2f}")
    print(f"  H  (Sensible Heat) : {results['H']:>8.2f}")
    print(f"  Le (Latent Heat)   : {results['Le']:>8.2f}")
    print(f"  G  (Ground Heat)   : {results['G']:>8.2f}")
    print(f"  Qp (Precipication) : {results['Qp']:>8.2f}")
    print(f"  " + "-"*31)
    print(f"  NET ENERGY         : {results['Net_Energy']:>8.2f}")
    print("-" * 50)
    
    # Evaluate if Qp overpowers G
    print(" ANALYSIS:")
    if results['Snow_will_stick']:
        if results['Net_Energy'] < 0:
            print("  [!] THE OVERALL THERMAL ENERGY LOSS (NET ENERGY < 0) ALLOWS SNOW TO STICK.")
        else:
            print("  [!] PRECIPITATION COOLING (Qp) OVERPOWERS GROUND HEAT (G).")
    else:
        if results['Precip_Rate_mm_h'] == 0:
            print("  [-] NO PRECIPITATION FORECASTED TO STICK.")
        else:
            print("  [\u2713] GROUND HEAT (G) REMAINS STRONGER THAN PRECIPITATION COOLING (Qp).")
        
    print(f"\n  PREDICTION: Will snow stick? -> {'YES' if results['Snow_will_stick'] else 'NO'}")
    print("="*50 + "\n")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Execution interrupted by user.")
    except Exception as e:
        # Any remaining unexpected error that wasn't blocked explicitly
        # We ensure it bubbles up with full context instead of silently masking
        logger.critical(f"FATAL ERROR: {type(e).__name__}: {str(e)}")
        sys.exit(1)
