# Street graph extract

`kyzylorda.json.gz` (~360 KB) is an Overpass API extract of `highway` ways for the bounding box
`44.78,65.40,44.90,65.62`. The router builds its graph from it, so the app works right after cloning.

Data © OpenStreetMap contributors, available under the Open Database Licence (ODbL):
https://www.openstreetmap.org/copyright

Recreate or refresh it (from `backend/`; Overpass is a shared free server, run it rarely):

    python -m app.routing.import_osm
