# Kamera-Recorder für Home Assistant

Home-Assistant-App (Add-on) für Home Assistant OS. Bedienung: [DOCS.md](kamera_recorder/DOCS.md)

## Installation

**Ohne GitHub:** Die App „Samba share“ installieren und den Ordner `kamera_recorder` in die Freigabe `local_apps` kopieren (früher `addons`). Dann im App-Store über das Menü oben rechts nach Updates suchen. Der Kamera-Recorder erscheint unter den lokalen Apps.

**Über GitHub:** Dieses Verzeichnis als Repository hochladen und dessen Adresse im App-Store unter *Repositories* eintragen.

Die erste Installation dauert einige Minuten, weil Home Assistant die App selbst zusammenbaut.

## Tests

    pip install aiohttp numpy
    python -m unittest discover tests
