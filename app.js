// =======================================================================
// CONFIGURATION & STATIC GLOBALS
// =======================================================================
const CONFIG = {
    albedo: 0.15,
    groundHeatFluxWm2: 50.0 // Assumed strongly positive due to warm weather
};

// =======================================================================
// ATOMIC STATE MANAGEMENT - strict adherence to rules for LocalStorage
// =======================================================================
class StateManager {
    static ATOMIC_KEY = 'rst_state_v1';

    static atomicUpdate(zipCode, predictionResult) {
        // 1. READ: Load existing state securely from local browser storage
        let stateData = {};
        const raw = localStorage.getItem(this.ATOMIC_KEY);
        if (raw) {
            try {
                stateData = JSON.parse(raw);
            } catch (e) {
                if (e instanceof SyntaxError) {
                    console.error("Failed to decode localStorage. Data corrupted.");
                    // Implement explicit precision error handling requirement 
                    throw new Error("JSONDecodeError: Local storage state is corrupted.");
                }
                throw e;
            }
        } else {
            console.log(`[${this.ATOMIC_KEY}] not found. Initializing a fresh state.`);
        }

        if (typeof stateData !== 'object' || stateData === null) {
            stateData = {};
        }
        if (!stateData.historical_runs) {
            stateData.historical_runs = {};
        }

        // 2. MERGE: Append without altering other past historical lookup entries
        stateData.last_run = zipCode;
        stateData.historical_runs[zipCode] = predictionResult;

        // 3. TEMP WRITE
        const tempKey = this.ATOMIC_KEY + '_tmp';
        try {
            localStorage.setItem(tempKey, JSON.stringify(stateData));
        } catch (e) {
            // Distinguish specific library/browser errors mapping back to permissions
            throw new Error(`PermissionError/QuotaExceededError writing to temp storage: ${e.message}`);
        }

        // 4. SWAP: Equivalent of atomic transaction in localStorage
        try {
            const finalData = localStorage.getItem(tempKey);
            localStorage.setItem(this.ATOMIC_KEY, finalData);
            localStorage.removeItem(tempKey);
        } catch (e) {
            throw new Error(`SwapError: Failed to atomically swap data: ${e.message}`);
        }

        console.log("Local state persistently updated via browser's atomic write sequence.");
    }
}

// =======================================================================
// API AND DATA INGESTION
// =======================================================================
async function fetchCoordinates(zipCode) {
    const url = `https://api.zippopotam.us/us/${zipCode}`;
    const resp = await fetch(url);
    if (!resp.ok) {
        if (resp.status === 404) {
            throw new Error(`LocationNotFound: Could not find coordinates for ZIP code ${zipCode}.`);
        }
        throw new Error(`HTTPStatusError: ZIP Code lookup failed with status ${resp.status}`);
    }

    let data;
    try {
        data = await resp.json();
    } catch (e) {
        throw new Error("JSONDecodeError: Invalid JSON response from ZIP API.");
    }

    // Schema validation checks mapping to our requirements
    if (!data.places || data.places.length === 0) {
        throw new Error("ValidationError: No places array in geocoding response. Invalid zip behavior.");
    }

    const place = data.places[0];
    return {
        latitude: parseFloat(place.latitude),
        longitude: parseFloat(place.longitude)
    };
}

async function fetchWeatherData(lat, lon, targetDateStr) {
    const url = new URL("https://api.open-meteo.com/v1/forecast");
    url.searchParams.append("latitude", lat);
    url.searchParams.append("longitude", lon);
    url.searchParams.append("hourly", "temperature_2m,precipitation,cloud_cover,shortwave_radiation");
    url.searchParams.append("timezone", "auto");
    url.searchParams.append("start_date", targetDateStr);
    url.searchParams.append("end_date", targetDateStr);

    const resp = await fetch(url.toString());
    if (!resp.ok) {
        throw new Error(`HTTPStatusError: Weather API returned status ${resp.status}`);
    }

    let data;
    try {
        data = await resp.json();
    } catch (e) {
        throw new Error("JSONDecodeError: Invalid JSON response from Weather API.");
    }

    // Validation extraction protocol mapped directly from Python port
    if (!data.hourly) {
        throw new Error("ValidationError: Missing 'hourly' object in Weather API response.");
    }

    const h = data.hourly;
    const filterNulls = (arr) => arr.filter(x => x !== null);

    const temps = filterNulls(h.temperature_2m);
    const precips = filterNulls(h.precipitation);
    const clouds = filterNulls(h.cloud_cover);
    const swrs = filterNulls(h.shortwave_radiation);

    if (temps.length === 0) {
        throw new Error(`DataExtractionError: No valid temperature data returned for target date ${targetDateStr}.`);
    }

    // Function extracting mathematical daily average
    const average = arr => arr.reduce((a, b) => a + b, 0) / arr.length;

    return {
        temperature_2m: average(temps),
        precipitation: average(precips),
        cloud_cover: average(clouds),
        shortwave_radiation: average(swrs)
    };
}

// =======================================================================
// CORE LOGIC & MATHEMATICAL MODEL (METRo Javascript Port)
// =======================================================================
function calculateEnergyBalance(weather, targetDateStr) {
    // 1. Rn: Net Radiation
    const sw_absorbed = weather.shortwave_radiation * (1 - CONFIG.albedo);
    const lw_net = -50.0 * (1.0 - weather.cloud_cover / 100.0);
    const rn = sw_absorbed + lw_net;

    // 2. H: Sensible Heat Flux
    const h_c = 10.0;
    const h = h_c * (weather.temperature_2m - 0.0);

    // 3. Le: Latent Heat Flux
    const le = -10.0;

    // 4. G: Ground Heat Flux
    const g = CONFIG.groundHeatFluxWm2;

    // 5. Qp: Heat from Precipitation
    const qp = -(weather.precipitation * 334000.0) / 3600.0;

    // Net Energy Constraint Calculation
    const net_energy = rn + h + le + g + qp;

    const qp_overpowers_g = Math.abs(qp) > g;

    // Boolean Logic Checks
    let snow_will_stick = false;
    if (weather.precipitation > 0 && net_energy < 0 && weather.temperature_2m <= 2.0) {
        snow_will_stick = true;
    } else if (qp_overpowers_g && weather.temperature_2m <= 0.0) {
        snow_will_stick = true;
    }

    const rnd = (val) => Math.round(val * 100) / 100;

    return {
        Rn: rnd(rn),
        H: rnd(h),
        Le: rnd(le),
        G: rnd(g),
        Qp: rnd(qp),
        Net_Energy: rnd(net_energy),
        Qp_overpowers_G: qp_overpowers_g,
        Snow_will_stick: snow_will_stick,
        Air_Temp_C: rnd(weather.temperature_2m),
        Precip_Rate_mm_h: rnd(weather.precipitation),
        Target_Date: targetDateStr
    };
}

// =======================================================================
// UI CONTROLLERS (Execution Runtime bindings)
// =======================================================================
document.addEventListener("DOMContentLoaded", () => {
    // STARTUP VALIDATION: fail-fast execution mandates for browser dependencies
    if (typeof Storage === "undefined") {
        showError("LocalStorageNotSupportedError: Required for atomic persistent state management.");
        document.getElementById("submit-btn").disabled = true;
        return;
    }
    if (typeof fetch === "undefined") {
        showError("FetchAPINotSupportedError: Browser does not support network requests requirement.");
        document.getElementById("submit-btn").disabled = true;
        return;
    }

    const form = document.getElementById("prognosis-form");
    const targetDateSelect = document.getElementById("target-date");
    const customDateGroup = document.getElementById("custom-date-group");
    const customDateInput = document.getElementById("custom-date");
    const loader = document.getElementById("loader");
    const loaderText = document.getElementById("loader-text");
    const submitBtn = document.getElementById("submit-btn");
    const errorBox = document.getElementById("error-message");
    const resultsPanel = document.getElementById("results-panel");
    const resetBtn = document.getElementById("reset-btn");

    // Dynamic UI listener for Custom Date select
    targetDateSelect.addEventListener("change", (e) => {
        if (e.target.value === "custom") {
            customDateGroup.classList.remove("hidden");
        } else {
            customDateGroup.classList.add("hidden");
        }
    });

    // Reset flow binding
    resetBtn.addEventListener("click", () => {
        resultsPanel.classList.add("hidden");
        resultsPanel.classList.remove("fade-in-up");

        form.classList.remove("hidden");
        form.classList.add("fade-in-up");
        errorBox.classList.add("hidden");
        submitBtn.classList.remove("hidden");
    });

    const getTargetDateString = () => {
        const val = targetDateSelect.value;
        const now = new Date();
        const formatDateString = (d) => {
            const offset = d.getTimezoneOffset();
            const dateStr = new Date(d.getTime() - (offset * 60 * 1000)).toISOString().split('T')[0];
            return dateStr;
        }

        if (val === "today") {
            return formatDateString(now);
        } else if (val === "tomorrow") {
            now.setDate(now.getDate() + 1);
            return formatDateString(now);
        } else if (val === "day-after") {
            now.setDate(now.getDate() + 2);
            return formatDateString(now);
        } else if (val === "custom") {
            const rawDate = customDateInput.value;
            if (!rawDate) {
                // Fail-safe default handler if they forgot to use the custom date calendar
                return formatDateString(now);
            }
            return rawDate; // In YYYY-MM-DD standard format straight from HTML5 date picker
        }
    };

    const updateLoaderText = (text) => {
        loaderText.textContent = text;
    };

    function showError(msg) {
        errorBox.textContent = `FATAL EXCEPTION\n\n${msg}\n\nExecution has been halted to adhere to robust architecture logic.`;
        errorBox.classList.remove("hidden");
    }

    // MAIN EXECUTION BOOTSTRAP PIPELINE
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        errorBox.classList.add("hidden");

        const zipCode = document.getElementById("zip-code").value.trim();
        const targetDateStr = getTargetDateString();

        // UI Pre-render loading transition
        submitBtn.classList.add("hidden");
        loader.classList.remove("hidden");

        try {
            updateLoaderText("Looking up coordinates from Zippopotam API...");
            const { latitude, longitude } = await fetchCoordinates(zipCode);

            updateLoaderText("Fetching meteorological blocks from Open-Meteo...");
            const weather = await fetchWeatherData(latitude, longitude, targetDateStr);

            updateLoaderText("Calculating METRo Energy Balance...");
            const results = calculateEnergyBalance(weather, targetDateStr);

            updateLoaderText("Saving persistent state atomically...");
            // Force strict storage handling per rules
            StateManager.atomicUpdate(zipCode, results);

            // Output Results into UI
            renderResults(results, zipCode);

            // End progression, slide panels cleanly
            form.classList.remove("fade-in-up"); // remove entry anim
            form.classList.add("hidden");
            loader.classList.add("hidden");

            resultsPanel.classList.remove("hidden");
            resultsPanel.classList.add("fade-in-up");

        } catch (error) {
            console.error(error);
            showError(error.message);
            loader.classList.add("hidden");
            submitBtn.classList.remove("hidden");
        }
    });

    const renderResults = (r, zip) => {
        document.getElementById("res-date").textContent = r.Target_Date;
        document.getElementById("res-zip").textContent = zip;
        document.getElementById("res-temp").textContent = `${r.Air_Temp_C} °C`;
        document.getElementById("res-precip").textContent = `${r.Precip_Rate_mm_h} mm/h`;

        document.getElementById("res-rn").textContent = r.Rn;
        document.getElementById("res-h").textContent = r.H;
        document.getElementById("res-le").textContent = r.Le;
        document.getElementById("res-g").textContent = r.G;
        document.getElementById("res-qp").textContent = r.Qp;

        const netEl = document.getElementById("net-energy-val");
        netEl.textContent = r.Net_Energy;
        netEl.style.color = r.Net_Energy < 0 ? 'var(--secondary)' : 'var(--primary)';

        const stickIndEl = document.getElementById("stick-indicator");
        if (r.Snow_will_stick) {
            stickIndEl.textContent = "YES";
            stickIndEl.className = "stick-indicator stick-yes";
        } else {
            stickIndEl.textContent = "NO";
            stickIndEl.className = "stick-indicator stick-no";
        }

        const analysisTextEl = document.getElementById("analysis-text");
        if (r.Snow_will_stick) {
            if (r.Net_Energy < 0) {
                analysisTextEl.textContent = "The overall thermal energy loss (Net Energy < 0) prevents surface melting, allowing snow to stick to the road.";
            } else {
                analysisTextEl.textContent = "Precipitation cooling (Qp) is severe enough to overwhelm the residual ground heat (G). Surface temperatures drop to stick levels.";
            }
        } else {
            if (r.Precip_Rate_mm_h === 0) {
                analysisTextEl.textContent = "No precipitation is currently forecasted to stick.";
            } else {
                analysisTextEl.textContent = "Ground heat (G) remains stronger than precipitation cooling (Qp), maintaining sufficient thermal energy to melt precipitation.";
            }
        }
    };
});
