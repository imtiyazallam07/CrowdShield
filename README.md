# Stampede Detection & Fire Alert System — Render Cloud Architecture

In this version of the project, the **Raspberry Pi 4B** runs edge AI (`model_qnrf_int8.tflite`) and GPIO sensor polling (`MQ-135` + `HW-484 v0.2`) locally, and **pushes live telemetry, heatmap frames, and raw video frames to a Render.com backend (`render_app/`)**, which hosts the exact **Sentinel (`index.html`)** and **Developer (`dev.html`)** frontends.

---

## Folder Structure

```text
Stampede detected and Fire alert system - Render/
├── config.json                # Set render.url here once deployed to Render.com
├── model_qnrf_int8.tflite     # INT8 quantized crowd-density model (NHWC float32 I/O)
├── render.yaml                # Render.com Blueprint (1 Gunicorn worker + 12 gthread threads)
├── run_pi.sh                  # Raspberry Pi 4B launcher
├── README.md
├── render_app/                # Deploy this folder (or repo root via render.yaml) to Render
│   ├── app.py                 # Flask cloud relay + static frontend host + SSE/MJPEG
│   ├── requirements.txt       # flask + gunicorn
│   └── frontend/              # Exact Sentinel (index.html) & Developer (dev.html) UIs
└── pi_sender/                 # Runs on the Raspberry Pi 4B
    ├── app.py                 # CSI camera + TFLite + GPIO sensors -> RenderClient
    ├── render_client.py       # Bounded-queue HTTP POST sender (/api/ingest + /api/ingest_frame)
    ├── camera.py
    ├── config.py
    ├── crowd_detector.py
    ├── safety_engine.py
    ├── sensors.py
    ├── test_sensors.py
    └── requirements.txt
```

---

## 1. Deploy `render_app/` to Render.com

1. Push this folder to a GitHub repository.
2. On Render.com, create a **New Web Service** (or use `render.yaml` Blueprint):
   - **Build Command**: `pip install -r render_app/requirements.txt`
   - **Start Command**:
     ```bash
     gunicorn --chdir render_app --worker-class gthread --threads 12 --workers 1 --timeout 120 --bind 0.0.0.0:$PORT app:app
     ```
     *(Important: keep `--workers 1` with `--threads 12` so all SSE/MJPEG browser clients share the same in-memory `RenderStateStore`.)*
   - **Optional Security**: Set `RENDER_SECRET` in Render Environment Variables (and set the same `"secret"` in `config.json` on the Pi).

Once deployed, copy your Render URL (for example: `https://stampede-fire-sentinel.onrender.com`).

---

## 2. Configure the Render URL on Raspberry Pi 4B

Open `config.json` and replace `https://YOUR-RENDER-APP.onrender.com` with your Render URL:
```json
  "render": {
    "url": "https://YOUR-RENDER-APP.onrender.com",
    "secret": "",
    "push_raw_frames": true,
    "raw_stream_fps": 6,
    "timeout_sec": 4.0
  }
```
Or pass it directly via CLI without editing `config.json`:
```bash
./run_pi.sh --render-url https://stampede-fire-sentinel.onrender.com
```

---

## 3. Setup & Run on Raspberry Pi 4B

```bash
cd "Stampede detected and Fire alert system - Render"
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r pi_sender/requirements.txt
chmod +x run_pi.sh install_autostart.sh
./run_pi.sh
```

### Auto-Start on Raspberry Pi Boot (`systemd`)
To start sending automatically on boot (waits patiently for internet if offline at boot without quitting):
```bash
./install_autostart.sh
```
Check live startup logs anytime with:
```bash
journalctl -u stampede-render.service -f
```

Then open your Render URL in any browser:
- `https://<your-app>.onrender.com/` → **Sentinel Safety Overview** (`index.html`)
- `https://<your-app>.onrender.com/dev.html` → **Developer Telemetry View** (`dev.html`)

---

## 4. Test Locally Before Deploying to Render

1. Start the Render relay locally:
   ```bash
   python render_app/app.py
   ```
   *(Listens on `http://localhost:10000`.)*
2. In another terminal, run the Pi sender in `--mock` mode pointed at the local Render relay:
   ```bash
   python pi_sender/app.py --mock --render-url http://localhost:10000
   ```
3. Open `http://localhost:10000` in your browser.
