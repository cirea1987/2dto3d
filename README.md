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

The API accepts DXF, PNG, and JPEG files up to 10 MB; images are limited to 25 megapixels. Uploads are stored under `backend/data/drawings` during local runs. The MVP does not yet include DWG conversion or authentication. Recognition can run without an AI provider and will then leave the drawing for manual review.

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

Dimension evidence includes the raw override text, the optional text from the DXF dimension graphics block, the dimension type, and the geometric measurement. The graphics block may be absent, stale, rounded or manually overridden; neither it nor the measurement is automatically treated as an authoritative model parameter. Angular geometric measurements are labeled in degrees.

Generated models are checked for valid B-Rep topology, exactly one solid, positive volume, parameter-derived bounding-box and analytical-volume consistency, through-hole axis/diameter/depth consistency, STEP export/import dimension and volume consistency, and a non-empty binary STL mesh. Retrieve a JSON validation report at `GET /api/models/{id}/validation`, model details at `GET /api/models/{id}`, and STL preview at `GET /api/models/{id}/stl`. List immutable drawing-derived versions with `GET /api/drawings/{id}/models`. Version metadata is stored in a local SQLite database under `backend/data/models`.

These are geometric consistency checks, not machining, material, tolerance, or safety approval. Recognition candidates still require a human to check the original drawing and all model parameters. The implementation does not infer a production-ready model from arbitrary drawings.

The web app shows the generated STL with orbit/zoom controls and provides STEP/STL downloads. Each build creates a new immutable version; drawing-linked versions keep the source drawing ID and SHA-256 so source changes can be detected.

If recognition returns no model request, the drawing workflow asks users to select a supported part type and fill required parameters rather than supplying example dimensions. Omitted optional hole parameters mean no corresponding holes. A shape that is not supported cannot be reconstructed by selecting a different type. Confirmation records the user's parameter review, and successful model validation checks the generated model against those parameters, not against the original drawing.

For DXF drawings declared in millimeters, recognition also lists up to 100 model-space circles and planar, straight-edged closed lightweight polylines as individual profile candidates. The user can select one and supply a thickness to populate existing solid-disc or polygon-extrusion parameters, then review and confirm before building. Coordinates are translated to a local origin. Each candidate is a solid extrusion, not a reconstruction of the drawing: holes, separate lines and arcs, other views, and relationships between profiles are not inferred. Other units and unsupported profiles are not converted automatically.

Recognition also proposes pairs of circles whose 2D centers differ by at most 0.00001 mm, with both source handles and measured diameters. These are geometric candidates only, not verified holes or view associations; their axis, depth and physical meaning require review. At most 100 pairs are listed, and they are limited to the extracted profile candidates.

The `features` part type supports up to 20 ordered `cylinder` and `box` operations, each marked `add` or `cut`. For a cylinder, `origin_mm` is the center of the starting face, `axis` is `x`, `y`, or `z`, and positive `length_mm` extends along that axis. For a box, `origin_mm` is its minimum corner and `size_mm` contains positive X, Y, Z lengths. The first operation must add material; subsequent operations must change volume, and the final result must be one valid solid. For example:

```json
{
  "part_type": "features",
  "parameters": {
    "features": [
      {"kind": "cylinder", "operation": "add", "origin_mm": [0, 0, 0], "axis": "x", "diameter_mm": 20, "length_mm": 30},
      {"kind": "box", "operation": "add", "origin_mm": [5, -5, 0], "size_mm": [10, 10, 20]},
      {"kind": "cylinder", "operation": "cut", "origin_mm": [0, 0, 0], "axis": "x", "diameter_mm": 8, "length_mm": 30}
    ]
  }
}
```

In the drawing workflow, users must determine the 3D positions, operation and depths themselves and explicitly confirm them; a 2D circle diameter can be copied into a cylinder feature without assuming that it is a hole. Combined features are checked for a single valid B-Rep and STEP/STL export consistency, but not independently against analytical dimensions, hole positions, or drawing projections. View separation and cross-view matching are not yet implemented.

PNG/JPEG drawings can be previewed and linked to manually entered model parameters through the same review and confirmation workflow. Image dimensions, units, and views are **not** recognized automatically. The built-in flange represents a flat disc with through-holes, not a flange with a boss; unsupported features, conflicting dimensions, and missing measurements must be resolved separately. Example parameter templates are not extracted dimensions. STL is a triangle mesh suitable for import into tools such as 3ds Max; STEP retains the CAD solid.

After upload, `GET /api/drawings/{id}/precheck` checks the source units, presence of model-space geometry and CAD dimension entities, dimension text overrides, and block references. For images it requests a DXF or manual measurements. Findings distinguish missing information from items requiring review and are shown in the web app. This is a preliminary check, not a completeness, view-matching, dimension-conflict, reconstruction-success, or machining-readiness guarantee. Manual confirmation remains required.
