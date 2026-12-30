# Oju

**A live map of Nigeria built only from public data.** Oju (Yoruba for "eye") shows what is happening in each of the 36 states and the FCT: news reports of attacks, accidents, fires, floods and outbreaks; weather; satellite fire detections; disaster alerts; internet outages; emergency numbers; and the nearest police stations, hospitals and fire stations. It works best on a phone and can be installed from the browser like an app.

It also has a private mode. You can give your own contacts an area (Lekki, Wuse, Bodija…) and Oju shows who is close to you. That list is encrypted on your phone and never leaves it.

**Live site:** https://thespaceio.github.io/oju/

## What you see

| Layer | Source | How fresh | Key needed |
|---|---|---|---|
| Incident reports per state | RSS feeds of 12 Nigerian newsrooms, plus the [GDELT](https://www.gdeltproject.org/) news index | every 30 min | no |
| Weather in each state capital | [Open-Meteo](https://open-meteo.com/) | every 30 min | no |
| Satellite fire detections | [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/) VIIRS NOAA-20 | every 30 min | free `FIRMS_MAP_KEY` |
| Floods, droughts and other disasters | [GDACS](https://www.gdacs.org/) | every 30 min | no |
| Internet outages | [Cloudflare Radar](https://radar.cloudflare.com/outage-center) | every 30 min | free `CLOUDFLARE_RADAR_TOKEN` |
| Traffic flow and incidents | [TomTom](https://developer.tomtom.com/) tiles, drawn in your browser | live | free key, entered in the app |
| Police, hospitals, fire stations | [OpenStreetMap](https://www.openstreetmap.org/) via Overpass | weekly | no |
| Areas for contacts | OpenStreetMap places and LGAs, with [nigeria-lga-data](https://www.npmjs.com/package/nigeria-lga-data) (MIT) as a fallback | weekly | no |
| State boundaries | [geoBoundaries](https://www.geoboundaries.org/) gbOpen (CC BY 4.0) | on demand | no |
| Emergency numbers | NCC, MTN Nigeria and a Pulse Nigeria list, each labelled with its source | by hand | no |

A source that fails is shown as failed in the app ("14 of 18 sources live") instead of quietly disappearing.

## Incidents, not headlines

Four newsrooms reporting one attack count as one incident. Stories are grouped when they share a state and a category, appear within 36 hours of each other, use enough of the same distinctive words and don't report different death tolls ([`pipeline/oju/events.py`](pipeline/oju/events.py)). Each incident shows how many outlets reported it, links to every one of them, and carries the highest toll any of them gave for people killed, abducted, injured or missing.

Incidents are pinned to the most specific place the story names inside its state: a village, a neighbourhood, a town or an LGA from OpenStreetMap. When none is named, the incident stays at state level.

## The last 90 days

Every incident Oju groups is kept in a 90-day record that carries over from run to run (`pipeline/oju/history.py`). Days before Oju started are filled in from the archives of Nigerian newsrooms that run WordPress, through its public search with a date filter (keywords like gunmen, kidnapped and flood), a few searches each run, then grouped into incidents the same way as live news. Those filled-in days come from fewer outlets and only match those keywords, so they show in a lighter shade and undercount. (GDELT's archive and ACLED were tried first: GDELT returns only a handful of articles for past days, and ACLED's free research access is delayed by 12 months.) Each state shows incidents per week, incidents with deaths or kidnappings, reported killed and abducted, the change over the last 30 days against the 30 before, and the most affected local government areas, found by placing each incident inside the [geoBoundaries](https://www.geoboundaries.org/) LGA outlines. The **90 days** tab compares all 37 states.

## Danger zones, SOS and "I'm safe"

* A serious incident pinned to a place draws a zone on the map (2 to 8 km depending on how precise the place is) that fades over 12 hours, or 24 for incidents with deaths or kidnappings. If you are inside one, Near me says so.
* **SOS** is in the top bar on every screen. It offers 112 first, then a message with your location that opens in WhatsApp or SMS for each emergency contact, or in the share sheet for a group. **I'm safe** does the same with a calmer message. You mark emergency contacts in your encrypted contacts; Oju never sends anything itself.

## Alerts

* **Telegram channel.** Every run posts new serious incidents (severity 2 or 3) to a Telegram channel, at most eight per run and never the same incident twice. Each message carries state and category hashtags such as `#Benue #Security`, so people can search for their state.
* **Watch list.** In the app you can watch states. While Oju is open on your phone or in a browser tab, it notifies you about new serious incidents there. A static site cannot wake a closed app, which is what the Telegram channel is for.

## How a state gets its colour

Each story is sorted by plain keyword rules in [`pipeline/oju/classify.py`](pipeline/oju/classify.py) into a category (security, accidents, fire, flood and weather, health, protests, power and fuel, scams and cyber, traffic) and a severity from 0 to 3. Severity 3 means the report mentions deaths, injuries, abductions or an explosion. Stories are placed on a state only when they name it clearly, through [`pipeline/oju/gazetteer.py`](pipeline/oju/gazetteer.py). Ambiguous words such as Niger, Delta, Rivers and Plateau only count with "State" after them or through a town in that state, and "Niger Delta" never counts.

Scores are built from incidents, not stories. An incident reported by more outlets weighs a little more, up to double.

* **Alert:** a severity 3 incident in the last 12 hours, a weighted score of 8 or more in the last 24 hours, an orange or red GDACS alert, or an ongoing internet outage.
* **Watch:** a score of 2 or more, a weather warning (heavy rain, extreme heat, thunderstorm, poor visibility), any GDACS alert or any outage.
* **Calm:** nothing of the above.

The app lists the reasons for every colour. Satellite fires never change a state's colour, because in the dry season most of them are farm and bush burning.

## What Oju is not

Oju reads public information. It does not track people, scan or probe anyone's systems, or touch cameras, phones or private data. News reports can be late, duplicated or wrong, and keyword rules make mistakes, so every story links back to the publisher. In an emergency, call 112.

## Privacy

* The site is static (GitHub Pages). There are no accounts, no analytics and no server that receives anything from you.
* Your location is read by your browser only when you tap "Use my location" and is used on the device.
* Private contacts are encrypted in the browser with AES-GCM under a key derived from your passphrase (PBKDF2-SHA256, 310,000 rounds). The plain list exists only in memory while unlocked and locks again after 10 minutes without use. Backups are encrypted the same way.
* The page runs under a strict Content Security Policy: scripts and styles only from the site itself, and network requests only to the site, OpenFreeMap tiles and TomTom tiles.

## Run it yourself

```bash
pip install -r requirements-dev.txt
PYTHONPATH=pipeline python -m oju.build --out web/data   # collect data once
python -m http.server -d web 8000                        # open http://localhost:8000
```

Tests:

```bash
python -m pytest -q tests
node --test tests/js/web.test.mjs
python tests/e2e/check_app.py http://localhost:8000/      # optional, needs Playwright and Chrome
```

## Deploying your own copy

1. Fork the repository and set **Settings → Pages → Source** to **GitHub Actions**.
2. Optional secrets under **Settings → Secrets and variables → Actions**: `FIRMS_MAP_KEY` ([get one](https://firms.modaps.eosdis.nasa.gov/api/map_key/)), `CLOUDFLARE_RADAR_TOKEN` (a Cloudflare API token with Radar read access) and `TELEGRAM_BOT_TOKEN` (from @BotFather). Optional variables on the same page: `TELEGRAM_CHAT_ID` (the channel's @username, with the bot added as an admin) and `OJU_TELEGRAM_URL` (the channel's `https://t.me/…` link, shown in the app).
3. Run the **Refresh state boundaries** workflow once, then **Collect live data and publish**. After that the second workflow runs every 30 minutes.

GitHub pauses scheduled workflows in a repository that has had no activity for 60 days; re-enable it from the Actions tab if that happens.

## Layout

```
pipeline/oju/    collectors, classifier, gazetteer, geometry, build
pipeline/data/   states, emergency numbers, feeds, LGA list
web/             the app: HTML, CSS, ES modules, MapLibre (vendored), service worker
tests/           pytest suite, Node tests for the browser code, a Playwright check
scripts/         boundary download
```

## Licence

MIT for Oju's code. MapLibre GL JS is BSD-3-Clause. Data belongs to its sources and is shown under their terms, with attribution in the app.
