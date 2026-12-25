# Kamera-Recorder

Nimmt Kameras auf dein NAS auf: bei Bewegung im Bild, durch Bewegungsmelder aus Home Assistant, durchgehend oder von Hand.

## Einrichten

1. **NAS einbinden:** In Home Assistant unter *Einstellungen → System → Speicher → Netzwerkspeicher hinzufügen*. Als Verwendung „Medien“ oder „Freigabe“ wählen.
2. **App öffnen** und unter *Einstellungen* das NAS und dein Handy auswählen.
3. **Kamera hinzufügen**, entweder aus Home Assistant oder direkt als IP-Kamera. Bei IP-Kameras findet die ONVIF-Suche die Stream-Adressen selbst. ONVIF muss dafür meist erst in der App des Kameraherstellers eingeschaltet werden.

Die Aufnahmen liegen als MP4 unter `Kamera-Aufnahmen/<Kamera>/<Datum>/`.

## Welche Einstellung für welche Kamera?

| Kamera | Empfehlung |
|---|---|
| IP-Kamera (Reolink, Hikvision, Tapo …) | „IP-Kamera direkt“ mit Nebenstream für die Bewegungserkennung |
| Kamera mit Videostream in Home Assistant | „Kamera aus Home Assistant“, Übertragung „Automatisch“ |
| Akku- und Cloud-Kamera (Ring, Blink, Nest) | Zusätzlich „Nur bei Auslösung verbinden“ und den Bewegungsmelder der Kamera auswählen |

## Kameras steuern

Das Bedienfeld erscheint unter dem Livebild, in der App und in der Dashboard-Karte. Pfeile und Zoom gedrückt halten, beim Loslassen hält die Kamera an.

| Kamera | Einstellung unter *Bearbeiten* | Möglich |
|---|---|---|
| Reolink, in Home Assistant eingebunden | „Kamera aus Home Assistant“: nichts nötig. „IP-Kamera direkt“: bei *Kamera steuern* „Über die Kamera in Home Assistant“ wählen | Schwenken, Zoom, Positionen, Licht, Sirene, Verfolgen |
| ONVIF-Kamera direkt | *Kamera steuern* „Direkt über ONVIF“. Die ONVIF-Suche stellt das selbst ein | Schwenken, Zoom, Positionen |
| ONVIF-Kamera, in Home Assistant eingebunden | nichts nötig | Schwenken, Zoom |

- Angezeigt wird nur, was die Kamera meldet. Bei der ONVIF-Integration von Home Assistant ist das nicht erkennbar, dort erscheinen die Pfeile immer. Hat die Kamera keinen Motor, *Steuerung im Livebild zeigen* ausschalten.
- **Die Steuerung geht nicht?** Unter *Bearbeiten* auf „Steuerung prüfen“ tippen. Dort steht, was die App gefunden hat. „Testbewegung nach links“ bewegt die Kamera kurz und zeigt, ob der Befehl ankam. Befehle und Fehler stehen im Protokoll der App.
- **Reolink-Zoom fehlt?** In Home Assistant beim Gerät die deaktivierten Tasten „PTZ zoom in“ und „PTZ zoom out“ aktivieren.
- **Positionen** legst du in der App des Kameraherstellers an.
- **Bewegungserkennung:** Beim Steuern und einige Sekunden danach löst Bewegung im Bild keine Aufnahme aus. Bewegungsmelder lösen weiter aus. Schwenkt die Kamera von selbst, etwa beim automatischen Verfolgen, kann das als Bewegung zählen.
- **Ausgeblendete Bereiche** gelten für die Bildposition und wandern beim Schwenken nicht mit.

## Personen, Fahrzeuge und Tiere erkennen

Unter *Bearbeiten → Nur auslösen bei* auswählen. Gezählt wird nur, was sich im bewegten Bereich befindet: Ein geparktes Auto löst nichts aus. Die Auswertung läuft auf deinem Gerät, es gehen keine Bilder ins Internet. Kleine, weit entfernte oder nachts schlecht sichtbare Objekte können übersehen werden. Wo nichts fehlen darf, besser jede Bewegung aufnehmen.

Bewegungsmelder aus Home Assistant lösen immer aus, auch ohne erkanntes Objekt.

## Sensoren in Automationen nutzen

Für jede Kamera entstehen Sensoren, zum Beispiel für „Einfahrt“:

| Sensor | An, wenn |
|---|---|
| `binary_sensor.kamera_einfahrt_bewegung` | sich im Bild etwas bewegt |
| `binary_sensor.kamera_einfahrt_person` (`_fahrzeug`, `_tier`) | das ausgewählte Objekt erkannt wurde |
| `binary_sensor.kamera_einfahrt_aufnahme` | gerade aufgenommen wird |

Bewegung und Objekte gibt es nur bei Kameras mit Bewegungserkennung im Bild. Sie melden auch, wenn die Kamera nicht scharf ist. Beispiel:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.kamera_einfahrt_person
    to: "on"
conditions:
  - condition: sun
    after: sunset
actions:
  - action: light.turn_on
    target:
      entity_id: light.einfahrt
```

Die Sensoren lassen sich in Home Assistant nicht umbenennen oder einem Bereich zuordnen.

## Karte fürs Dashboard

1. In der App unter *Einstellungen → Karte fürs Dashboard* auf „Karte installieren“ tippen und den Hinweis dort befolgen.
2. Im Dashboard: *Bearbeiten → Karte hinzufügen → Kamera-Recorder*.

Im Editor der Karte wählst du die Kameras und die Darstellung: abwechselnd alle paar Sekunden oder nebeneinander. Mit „Nur bei Bewegung oder Aufnahme“ erscheint die Karte nur, wenn etwas passiert. Antippen öffnet das Livebild, Wischen oder die Pfeile wechseln die Kamera von Hand.

**Steuern in der Karte:** Bei steuerbaren Kameras liegen Kreuz und Zoom halb durchsichtig im Bild. Das Zahnrad öffnet Positionen, Licht, Verfolgen und Sirene. Beim Steuern zeigt die Karte Livevideo und wechselt nicht zur nächsten Kamera, bis etwa 15 Sekunden nach der letzten Bedienung. Die Leiste schließt sich nach einer Minute ohne Bedienung. Sehr kleine Bilder zeigen nur das Zahnrad, die Pfeile liegen dann in der Leiste. Abschalten lässt sich das im Editor mit „Steuerkreuz im Bild“.

**Reihenfolge:** Im Editor verschiebst du die Kameras mit ▲ und ▼. In dieser Reihenfolge wechseln sie sich ab oder stehen nebeneinander. Springt die Karte bei Bewegung zu einer Kamera, geht es danach von dort aus weiter. Sobald du sortierst, sind die gezeigten Kameras fest ausgewählt. Eine später hinzugefügte Kamera hakst du dann im Editor an.

Als YAML, `cameras` gibt auch hier die Reihenfolge vor:

```yaml
type: custom:kamera-recorder-card
cameras:
  - einfahrt
  - garten
layout: rotate     # rotate oder grid
interval: 8        # Sekunden bis zum Wechsel
show: always       # always oder motion
steer: true        # Steuerkreuz im Bild
```

Benutzer ohne Administratorrechte brauchen eine Freigabe, siehe unten. Um die Karte abzulegen, hat die App Schreibzugriff auf den Konfigurationsordner von Home Assistant. Sie schreibt dort nur `www/kamera-recorder-card.js`.

Vor dem Deinstallieren der App die Karte aus dem Dashboard, den Eintrag unter *Einstellungen → Dashboards → Ressourcen* und die Datei von Hand löschen.

## Freigabe für Familie und Wandtablet

Unter *Einstellungen → Freigabe für Familie und Tablet* wählst du Benutzer und Kameras aus. Diese Benutzer sehen Bilder, Livebild und ob gerade aufgenommen wird. Aufnahmen, Einstellungen und Löschen bleiben Administratoren vorbehalten. Neue Kameras sind nie automatisch freigegeben. Mit „Diese Kameras auch steuern lassen“ dürfen sie zusätzlich schwenken, zoomen, Positionen anfahren und das Licht schalten, aber nicht die Sirene.

- **Wandtablet:** Lege dafür einen eigenen Benutzer ohne Adminrechte an.
- **Seitenleiste:** Der Eintrag „Kameras“ erscheint bei allen Benutzern. Ohne Freigabe sehen sie dort nur einen Hinweis. Jeder kann ihn in seinem Profil ausblenden.
- **Medien:** Alles unter `/media` können in Home Assistant alle Benutzer unter „Medien“ öffnen. Ist das NAS als „Medien“ eingebunden, gilt das auch für deine Aufnahmen. Mit der Verwendung „Freigabe“ sind sie dort nicht sichtbar. Die Vorschaubilder der letzten 50 Handy-Benachrichtigungen liegen immer unter „Medien“.
- **Sensoren:** Ihre Zustände sind wie alle Entitäten für jeden Benutzer lesbar.

## Zeitraffer und Tagesrückblick

- **Zeitraffer:** je Kamera einschaltbar, ein Bild pro Minute. Das Video entsteht nach Mitternacht.
- **Tagesrückblick:** entsteht nachts aus allen Ereignissen des Tages, höchstens 80 Aufnahmen. Unter *Aufnahmen* lässt er sich auch sofort erstellen. Auf einem Raspberry Pi kann das länger dauern.

Beide werden wie andere Aufnahmen aufgeräumt. „Schützen“ behält sie dauerhaft.

## Gut zu wissen

- **Cloud-Kameras:** Bietet die Kamera in Home Assistant keinen normalen Videostream an, nimmt die App etwa ein Bild pro Sekunde auf, ohne Ton. Manche liefern dabei nur das letzte gespeicherte Bild.
- **Verzögerung:** Kameras aus Home Assistant laufen einige Sekunden hinterher. Fehlt das Ende einer Bewegung, den Nachlauf erhöhen.
- **NAS nicht erreichbar:** Aufnahmen landen im Zwischenspeicher und werden später übertragen. Ist er voll, wird nicht mehr aufgenommen.
- **Vorlauf:** Er liegt im Arbeitsspeicher und schont die SD-Karte. Rechne grob mit 25 bis 30 MB je Kamera bei 8 Mbit/s.
- **Scharfschalten:** Ist der Zustand der Alarmanlage oder des Schalters unbekannt, wird aufgenommen.
- **H.265:** Nicht jeder Browser spielt es ab. Herunterladen geht immer, sonst die Kamera auf H.264 stellen.
- **App-Neustart:** Unterbrochene Aufnahmen werden beim nächsten Start fertiggestellt.

Beachte beim Filmen den Datenschutz: Öffentliche Wege und Nachbargrundstücke dürfen in der Regel nicht aufgenommen werden. Das Ausblenden von Bildbereichen wirkt nur auf die Bewegungserkennung, nicht auf das Video. Tonaufnahmen von Gesprächen können strafbar sein, der Ton lässt sich je Kamera abschalten.
