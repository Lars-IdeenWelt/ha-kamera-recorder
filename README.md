# Kamera-Recorder für Home Assistant

Nimmt deine Kameras auf ein NAS auf: bei Bewegung im Bild, durch einen Bewegungsmelder aus Home Assistant, durchgehend oder von Hand. Bedient wird alles direkt in Home Assistant.

[![Repository zu Home Assistant hinzufügen](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FLars-IdeenWelt%2Fha-kamera-recorder)

![Kameraübersicht mit Einfahrt, Garten und Haustür](bilder/kameras.png)

*Alle Bilder zeigen gezeichnete Beispielszenen.*

## Funktionen

- **Viele Kameraarten:** IP-Kameras (RTSP/ONVIF) und Kameras, die schon in Home Assistant eingebunden sind, auch Cloud-Kameras
- **Aufnahme bei Bewegung**, auf Wunsch nur bei Personen, Fahrzeugen oder Tieren. Die Erkennung läuft auf deinem Gerät, ohne Cloud
- **Vorlauf:** Das Video beginnt schon einige Sekunden vor der Bewegung
- **Kameras steuern:** Schwenken, Zoomen und Positionen bei Reolink- und ONVIF-Kameras, bei Reolink auch Licht und Sirene
- **Speichern auf dem NAS** mit automatischem Aufräumen. Ist das NAS nicht erreichbar, wird zwischengespeichert
- **Scharfschalten** nach Zeitplan, Alarmanlage oder Schalter
- **Benachrichtigung** mit Bild aufs Handy
- **Sensoren** für eigene Automationen, zum Beispiel „Person in der Einfahrt“
- **Zeitleiste, Zeitraffer und Tagesrückblick**
- **Dashboard-Karte** und **Freigabe** für Familie und Wandtablet

## Installation

Voraussetzung ist Home Assistant OS auf einem 64-Bit-Gerät (amd64 oder aarch64).

1. Auf den blauen Knopf oben klicken. Alternativ in Home Assistant unter *Einstellungen → Apps → App-Store → ⋮ → Repositories* diese Adresse eintragen:
   ```
   https://github.com/Lars-IdeenWelt/ha-kamera-recorder
   ```
2. Im Store **Kamera-Recorder** suchen und installieren. Das dauert einige Minuten, weil Home Assistant die App selbst zusammenbaut.
3. Das NAS unter *Einstellungen → System → Speicher* als Netzwerkspeicher einbinden, Verwendung „Freigabe“.
4. Die App starten, „Kameras“ in der Seitenleiste öffnen, unter *Einstellungen* das NAS auswählen und die erste Kamera hinzufügen.

In älteren Versionen von Home Assistant heißen Apps noch „Add-ons“. Die ausführliche Anleitung steht in der [Dokumentation](kamera_recorder/DOCS.md), Neuerungen im [Änderungsverlauf](kamera_recorder/CHANGELOG.md).

## Bilder

### Aufnahmen

Nach Kamera, Tag und Art filtern, ansehen, schützen oder löschen.

![Liste der Aufnahmen](bilder/aufnahmen.png)

### Zeitleiste

Alle Ereignisse eines Tages auf einen Blick.

![Zeitleiste mit Video](bilder/zeitleiste.png)

### Kamera einstellen

Empfindlichkeit wählen, Objekte festlegen und Bereiche ausblenden, die nichts auslösen sollen.

<img src="bilder/bearbeiten.png" alt="Fenster Kamera bearbeiten" width="560">

### Kamera steuern

In der Dashboard-Karte liegen Kreuz und Zoom direkt im Bild, das Zahnrad öffnet Positionen, Licht, Verfolgen und Sirene. Im großen Livebild steht die Steuerung unter dem Bild.

![Dashboard-Karte mit Steuerkreuz, daneben mit geöffneter Leiste](bilder/steuerung.png)

### Dashboard-Karte

Kameras abwechselnd, nebeneinander oder nur bei Bewegung zeigen, in deiner eigenen Reihenfolge. Eingestellt wird alles im Editor der Karte.

![Dashboard-Karte in drei Darstellungen und ihr Editor](bilder/dashboard-karte.png)

### Freigabe für Familie und Wandtablet

Ausgewählte Benutzer dürfen ausgewählte Kameras ansehen, aber nichts ändern oder löschen.

<img src="bilder/freigabe.png" alt="Freigabe in den Einstellungen" width="640">

### Auf dem Handy

<img src="bilder/handy.png" alt="Kameraübersicht auf dem Handy im dunklen Design" width="300">

## Datenschutz

Aufnahmen bleiben auf deinem NAS und in deinem Home Assistant. Öffentliche Wege und Nachbargrundstücke dürfen in der Regel nicht gefilmt werden, und Tonaufnahmen von Gesprächen können strafbar sein. Der Ton lässt sich je Kamera abschalten.

## Fehler melden

Bitte ein [Issue](https://github.com/Lars-IdeenWelt/ha-kamera-recorder/issues) mit dem Text aus dem Reiter *Protokoll* der App anlegen. Vorher Passwörter und Adressen unkenntlich machen.

## Für Entwickler

    pip install aiohttp numpy
    python -m unittest discover tests

Die Objekterkennung nutzt [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) (Apache 2.0, [Lizenz](kamera_recorder/recorder/model/LICENSE-YOLOX)).
