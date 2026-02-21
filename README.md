# RST Predictive Model (Road Surface Temperature)

This project contains a **Road Surface Temperature (RST) Predictive Model** that estimates whether snow will stick to the road surface based on environmental factors. It uses a simplified version of the **METRo Energy Balance Model** to calculate the net energy of the pavement.

The project features both a **Python CLI tool** and a **Browser-based Web Application** (perfect for hosting on GitHub Pages).

## How It Works

The model fetches current or future weather data and evaluates the thermal energy balance of the pavement using the following equation:

`Net Energy = Rn + H + Le + G + Qp`

*   **Rn (Net Radiation):** Incoming shortwave radiation (absorbed based on asphalt albedo) plus net longwave radiation.
*   **H (Sensible Heat Flux):** The effect of air temperature on the surface.
*   **Le (Latent Heat Flux):** Evaporative cooling.
*   **G (Ground Heat Flux):** Heat rising from the subsurface.
*   **Qp (Precipitation Heat):** The cooling effect of falling snow (latent heat of fusion).

If the precipitation cooling overpowers the ground heat and the net energy is negative (with air temperatures near or below freezing), the model predicts that **snow will stick**.

### APIs Used
*   **[Open-Meteo API](https://open-meteo.com/):** For hourly weather forecasting (Temperature, Precipitation, Cloud Cover, Shortwave Radiation).
*   **[Zippopotam.us API](http://www.zippopotam.us/):** To resolve continuous US ZIP codes to Latitude & Longitude coordinates.

---

## 1. Web Application (GitHub Pages Ready)

The `rst_web_app` directory contains a fully client-side implementation of the RST model. It requires **no backend server**, making it perfect for hosting directly on **GitHub Pages**.

### Features
*   **100% Client-Side:** Written in vanilla HTML, CSS, and JavaScript.
*   **Atomic State Management:** Uses the browser's `localStorage` to save historical prediction runs securely.
*   **Responsive UI:** Clean, animated interface with a loading pipeline.

### How to Host on your "GitHub Web Space" (GitHub Pages)
1. Upload the contents of this repository to a new repository on your GitHub account.
2. In your GitHub repository, go to **Settings** > **Pages**.
3. Under **Build and deployment**, select **Deploy from a branch**.
4. Set the branch to `main` (or `master`) and select the top-level folder (or the `/rst_web_app` folder if you move its contents to the root of the repository).
5. Click **Save**. Your site will be live at `https://<your-username>.github.io/<repository-name>/`.

*(Note: If you want the web app to be the main page of your repository, you should move the contents of the `rst_web_app` folder into the root directory of your repository before pushing).*

---

## 2. Python CLI Tool

The `rst_model.py` script provides a rigorous, terminal-based version of the model.

### Features
*   **Fail-Fast Execution:** Strict startup validations and precision error handling.
*   **Strict Schemas:** Uses `pydantic` for heavy data structure validation.
*   **Atomic File Operations:** Uses a safe Read-Merge-TempWrite-Swap sequence to update `rst_state.json` without risk of data corruption or mid-write crashes.

### Requirements
*   Python 3.12+
*   `httpx`
*   `pydantic`

### Installation & Usage
1. Install the required dependencies:
   ```bash
   pip install httpx pydantic
   ```
2. Run the model:
   ```bash
   python rst_model.py
   ```
3. Follow the on-screen prompts to enter a US ZIP code and select a target date.

## Strict Operational Rules Adherence
Both the Python CLI and the Javascript UI strictly adhere to robust engineering directives:
*   **Atomic Writes Only:** Direct overwrites are prohibited. Data is merged into a temporary space and safely swapped to avoid corruption.
*   **Explicit Error Handling:** Generic exceptions are avoided. Network, JSON parsing, and schema validation errors are caught specifically and halt execution immediately (Fail-Fast).
*   **Zero Silent Resets:** Corrupted state files will crash the application rather than silently resetting user data. Only a true `FileNotFound` allows for fresh initialization.
