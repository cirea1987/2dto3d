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

The API accepts DXF files up to 10 MB. Uploads are stored under `backend/data/drawings` during local runs. The MVP does not yet include DWG conversion or authentication. Recognition can run without an AI provider and will then leave the drawing for manual review.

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

When a DXF has been uploaded, `POST /api/drawings/{id}/recognize` extracts drawing units and dimension entities into a reviewable IR. Optional AI recognition uses an OpenAI-compatible chat-completions endpoint configured with `AI_API_BASE_URL`, `AI_MODEL`, and optionally `AI_API_KEY`; without these settings no drawing data is sent to an AI service. `POST /api/drawings/{id}/confirm` requires explicit review acknowledgement and `POST /api/drawings/{id}/build` refuses to run until confirmation. Every drawing-derived model version records the source drawing ID and SHA-256.

Generated models are checked for valid B-Rep topology, exactly one solid, positive volume, parameter-derived bounding-box and analytical-volume consistency, through-hole axis/diameter/depth consistency, STEP export/import dimension and volume consistency, and a non-empty binary STL mesh. Retrieve a JSON validation report at `GET /api/models/{id}/validation`, model details at `GET /api/models/{id}`, and STL preview at `GET /api/models/{id}/stl`. List immutable drawing-derived versions with `GET /api/drawings/{id}/models`. Version metadata is stored in a local SQLite database under `backend/data/models`.

These are geometric consistency checks, not machining, material, tolerance, or safety approval. Recognition candidates still require a human to check the original drawing and all model parameters. The implementation does not infer a production-ready model from arbitrary drawings.

The web app shows the generated STL with orbit/zoom controls and provides STEP/STL downloads. Each build creates a new immutable version; drawing-linked versions keep the source drawing ID and SHA-256 so source changes can be detected.
