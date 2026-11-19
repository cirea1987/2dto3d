# AI Mechanical CAD Converter

DXF-only MVP for uploading a mechanical drawing, counting model-space entities, displaying an SVG preview, and building a few constrained part types from explicit dimensions.

## Run locally on Windows

Requirements: Python 3.8 or newer and Node.js 16 or newer.

### Backend

In PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; interactive API docs are at `http://localhost:8000/docs`.

### Frontend

In a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### Docker Compose

From the project root:

```powershell
docker compose up --build
```

Open `http://localhost:5173`. Uploaded drawings are kept in the `drawing-data` Docker volume.

## Tests

From `backend` with the virtual environment activated:

```powershell
python -m pytest
```

The API accepts DXF files up to 10 MB. Uploads are stored under `backend/data/drawings` during local runs. The MVP does not yet include DWG conversion, authentication, AI recognition, or CAD generation directly from uploaded drawings.

## Parameterized CAD build API

`POST /api/models` builds and validates a STEP solid from explicit millimeter dimensions. Supported `part_type` values are `flange`, `stepped_shaft`, and `plate`. For example:

```json
{
  "part_type": "flange",
  "parameters": {
    "outer_diameter_mm": 80,
    "thickness_mm": 10,
    "center_hole_diameter_mm": 20,
    "bolt_hole_diameter_mm": 8,
    "bolt_circle_diameter_mm": 56,
    "hole_count": 4
  }
}
```

The response includes the model's bounding box and volume plus a `step_url`; fetch that URL to download the STEP file. CAD solids are checked for a single valid solid, positive volume, and successful STEP import/export round-trip before they are made available. Invalid or interfering dimensions return HTTP 422.

For a stepped shaft, provide an ordered `parameters.segments` array of `{ "diameter_mm": number, "length_mm": number }`. For a plate, provide an ordered, closed-by-implication `parameters.outline_mm` polygon, `thickness_mm`, and optional through-holes with `x_mm`, `y_mm`, and `diameter_mm`.

This is a deterministic geometry MVP, not drawing-to-CAD recognition. It does not infer missing dimensions or claim machining readiness. Model files are stored under `backend/data/models` locally or in the Docker data volume.
