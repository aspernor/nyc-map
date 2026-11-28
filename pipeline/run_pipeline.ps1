# Rebuild the version 6 preview data from the version 4 layout (run from the pipeline folder).
# Needs Python 3.11+ with: pip install -r requirements.txt
# Output goes to work/out_c; copy work/out_c/city-*.json into ../preview to view it.
$ErrorActionPreference = 'Stop'
python -I scripts/layout_v6.py
python -I scripts/build_v6.py work/out_a          # about 10 minutes
python -I scripts/landmarks_place.py work/out_a work/out_b
python -I scripts/projects_place.py work/out_b work/out_c
python -I scripts/country_build.py work/out_c
python -I scripts/city_terrain.py work/out_c
python -I scripts/layers.py work/out_c
Get-ChildItem work/out_c
