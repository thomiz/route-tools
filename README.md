# Generate activity wheel

Python script for generating an activity wheel infographics for multi day rides based on gpx data.

The wheel can be made from the command line or from a small web app that runs on your computer or in Docker and can fetch rides from Strava.

## Ways to run

- **Command line**: `generate-wheel.py` reads a GPX folder and writes the PNG or the interactive pages. Python with pip, or uv. → [Run script](#run-script)
- **Web app on your computer**: `./run-web-app.sh`, open http://localhost:8000. Needs uv and a `.env` file. → [Web app](#web-app)
- **Web app in Docker**: `./create-container-route-tools.sh`, open `http://<host>:8006`. Needs Docker and a `.env` file. → [Docker](#docker)

Both web app ways read the same `.env` (copy `.env.example`); the command line needs no `.env`.

## Example output

Example output for a weeks trip to Scotland. 

[Interactive map demo](https://thomiz.github.io/route-tools/activity_wheel.html)

![Example generated png output](docs/activity_wheel.png)

## Features

It reads all .gpx files in a folder (which you can export from Strava or any GPS device), places a cropped OpenStreetMap of your riding area in the center circle, wraps the continuous elevation profile of every ride around the perimeter, and labels each segment with the date, track name, distance, and elevation gain. It uses the first named track containing points, or the filename if no such name is available.

Ride labels curve along the rim, and each ride sector is proportional to its
share of the total distance. Zero-distance rides contribute to the totals but
have no sector. The top sector shows total distance, elevation gain, and elapsed
time (including pauses within recorded track segments, except train and ferry
rides). If only some rides have usable timing data, the time is marked partial.
OpenStreetMap attribution appears in the bottom-right corner of the image.
The output is cropped to the infographic with approximately 10 pixels of
padding on each edge.

Routes and their elevation profiles share a color for each day, cycling through
red, orange, yellow, green, blue, indigo, and violet. Rides with the same
displayed date use the same color. When a ride has no recorded start time, its
displayed date uses the first 10 characters of its filename. Black dots mark
the end of each GPX track.
The map uses higher-detail tiles and is rendered at the output resolution
by default, while retaining the same geographic coverage.

### Train and ferry rides

If you pause recording on a train or ferry, the GPX file has a long time gap
between two points. A gap of at least 10 minutes where the position moves at
least 1 km is treated as a train or ferry ride. Shorter stops, and longer stops
where you stayed in place (such as a café break), still count as part of the
ride.

- The map shows a train or ferry ride as a dotted line in the day's colour
  between the two points, with no black end dot.
- Its distance, time and elevation change are excluded from the ride's
  distance, elapsed time, and elevation gain, so all totals cover cycling
  only. The summary sector adds a separate `Train/ferry: ≈ … km` line.
- The distance is a straight line, so it underestimates the real route. The
  script cannot tell a train from a ferry.
- In the interactive day view, the elevation profile is split at each train or
  ferry ride and marked with a dotted line, so the height difference between
  stations is not shown as a climb.

Use `--transit-gap-min MINUTES` and `--transit-min-km KM` to change the
thresholds. If you stop recording and start a new GPX file after the train or
ferry, add `--transit-between-files`. A dotted line is then also drawn between
consecutive rides on the same date when they are at least that far apart in
both time and distance. This option is off by default, because a gap between
files may also be a car journey or a sorting issue.

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks" --transit-gap-min 15 --transit-min-km 2 --transit-between-files
~~~

## Prerequisites

Install the required libraries using pip:
~~~bash
pip install gpxpy matplotlib numpy requests pillow
~~~

With [uv](https://docs.astral.sh/uv/), `uv sync` installs everything, including the web app.

## Run script

Run the script with the directory containing your GPX files:

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks"
~~~

With uv, from the repository folder:

~~~bash
uv run python src/generate-wheel.py "path/to/gpx_tracks"
~~~

Every option below works the same way after `uv run python src/generate-wheel.py`.

### Arguments and switches

The directory argument is optional and defaults to `./gpx_tracks`. The generated
`activity_wheel.png` is saved in the repository's `docs` folder, which is
created automatically, regardless of the GPX folder or working directory.
An explicit `--output` path overrides this default. The script needs
internet access to download map tiles from `tile.openstreetmap.org`.

Use `--map-scale PERCENT` from **100 to 400 percent** (default: **100**) to
make basemap labels larger by using less-detailed map tiles. At 200%, tiles
come from one zoom level lower, making place labels approximately twice as
large; 400% uses two levels lower. Intermediate values are rounded to the
nearest tile zoom-level scale because tile zoom levels are discrete.

The basemap is resized to the final map resolution **before** drawing GPS
tracks, black end dots and dotted transit connections. These overlays are
always drawn at native output resolution: their positions, widths and sizes
do not change with `--map-scale`. The final PNG size, geographic coverage,
layout and information text resolution also stay unchanged.
This option is not available with `--interactive`.

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks" --map-scale 200
~~~

The default background is dark. Use `--background white` for a white image, or
`--background transparent` for a transparent PNG. For transparency, choose
`--transparent-theme light` (the default, with dark labels for a light
background) or `--transparent-theme dark` (with light labels for a dark
background). The map and summary sector remain visible.

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks" --background transparent --transparent-theme dark
~~~

If the default output cannot be written, use `--output` to choose another
filename in an existing writable folder:

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks" --output "$env:TEMP\activity_wheel_new.png"
~~~

### Interactive HTML pages

Use `--interactive` to write two linked HTML pages instead of the PNG:

~~~powershell
python src\generate-wheel.py "C:\path\to\gpx_tracks" --interactive
~~~

Both pages are saved in the repository's `docs` folder by default.

- `activity_wheel.html` is the interactive activity wheel. Click a ride's
  elevation profile, its label or its route on the centre map to open that day.
  Hover over a ride's sector or its map route to highlight both. Highlighting
  is per ride, even when several rides share a date; dotted train/ferry
  connections are included. Keyboard focus on a sector also highlights its route.
- `activity_wheel_day.html` shows the selected day on a zoomable map, with an
  elevation profile underneath. The profile is coloured by gradient (see the
  legend on the page), and hovering over the profile or the route shows the
  same position on both. Rides on the same date are shown together, with
  dashed lines between them in the profile. Use **← Activity wheel** to
  return, or the previous/next links to change day.

With `--output`, the wheel page uses the given `.html` filename and the day
page is saved next to it with `_day` added to the name. Keep the two files in
the same folder. The pages load Leaflet and the map tiles from the internet
when opened. `--background` and `--transparent-theme` also set the page colours.

### Publish on GitHub Pages

Generate the interactive pages, then commit and push the `docs` folder.
Interactive pages downloaded from the web app keep their names
(`activity_wheel.html`, `activity_wheel_day.html`), so they go into `docs/`
the same way.
In the repository's **Settings → Pages**, choose **Deploy from a branch**,
select the publishing branch and the **/docs** folder, then save.
Open `https://thomiz.github.io/route-tools/activity_wheel.html` once deployed.
Keep both generated HTML files together so their navigation links work.

These are static pages; no Python server is needed on your computer when
viewing the published site. Internet access is still required for Leaflet and
map tiles. Open the HTTPS site rather than local `file://` pages, which may
have their OpenStreetMap tile requests blocked due to a missing Referer.
Review the embedded route locations before publishing: the generated pages
contain the route data and will be publicly accessible.

## Web app

The same wheel can be made from a small web app, which runs in Docker or
directly on your computer. It takes GPX files or fetches rides from Strava,
offers every option the command line has, writes a PNG image or the
interactive pages, shows the totals, and lets you download the result.
Nothing is stored: the files and the result live in memory and are gone after
a restart.

### On your computer

`cp .env.example .env` once (the empty values are fine as long as you do not
use Strava), then `./run-web-app.sh`, and open http://localhost:8000. `uv`
installs the dependencies on the first run. Stop it with Ctrl+C. The log,
including error details, is in that terminal.

Options go to uvicorn: `./run-web-app.sh --port 8010` for another port;
`./run-web-app.sh --host 0.0.0.0` to open it from other devices on your network
at `http://<this computer's name>:8000` (then use that name as the Strava
callback domain, see below).

On Windows, where the script does not run, use from the repository folder:

~~~powershell
cd src
uv run --env-file ..\.env uvicorn web.main:app --log-config web/uvicorn_log_config.ini
~~~

To run it on a server instead, see **Docker**.

## Strava API app

Create or reuse an API application at https://www.strava.com/settings/api.
Set its **Authorization Callback Domain** to the host name you open the app
on — for example `localhost`, or your server's name if you open
`http://myserver:8006`. `localhost` always works. The callback domain has no
port, so `localhost` covers both the app on your computer (port 8000) and a
container on the same computer (port 8006).

### Set up .env

Copy `.env.example` to `.env` in the repository folder and fill in the Client
ID and Client Secret from the API application page:

~~~bash
STRAVA_CLIENT_ID=12345
STRAVA_CLIENT_SECRET=your-client-secret
# TZ=Europe/Oslo
~~~

`TZ` is only needed in Docker; see **Docker**. `.env` is git-ignored, so the
secret stays on your computer.

The app reads `.env` when it starts: restart it after a change (`Ctrl+C` and
`./run-web-app.sh` again, or `./create-container-route-tools.sh`).

Without the two Strava values the app still works with GPX files; the Strava
tab then says "Strava is not set up".

Press **Connect with Strava** once after each start. The app asks Strava for
`activity:read_all`, read access to all your activities, so private rides are
included. The tokens stay in memory only.

Several apps can share one Strava API application, and they then share its
request limit: by default 100 read requests per 15 minutes and 1,000 per day.
The web app keeps 10 requests free for those other apps and fetches at most
85 rides at a time. Only rides are fetched, of every cycling type; commutes
only when **Include commutes** is ticked.

**Stop fetching** under the progress bar stops a fetch and keeps the rides
fetched before it. A period with more than 85 rides is refused as soon as
they are found, without listing the rest. **Clear rides** forgets the fetched
rides, the dates and the wheel, but keeps the Strava connection, the options
and any GPX files.

## Docker

Copy `.env.example` to `.env` and fill it in. Set `TZ` in `.env` to your own
time zone, for example `TZ=Europe/Oslo`, so the from and to dates match your
local days; without it the container runs on UTC. Change `HOST_PORT` at the top
of `create-container-route-tools.sh` if 8006 is taken. Then run the script:

~~~bash
./create-container-route-tools.sh
~~~

Open `http://<host>:8006`. Logs are in `docker logs route-tools`. The
command-line tool is inside the container too, but its GPX files must be in the
container first, and the result is written inside the container (to
`/app/docs`), so copy both with `docker cp`:

~~~bash
docker cp gpx_tracks route-tools:/app/src/gpx_tracks
docker exec route-tools python generate-wheel.py "gpx_tracks"
docker cp route-tools:/app/docs/activity_wheel.png .
~~~

## How to use with Strava Data

The web app can fetch rides from Strava directly (see **Strava API app**); the
export steps below are the alternative.

1. Export from Strava:
   1. Single rides: Open any activity on Strava → click the ... (More) icon → Export GPX.
   2. Bulk export: Go to Strava Settings → My Account → Download or Delete Your Account → Request Your Archive. Unzip the archive and copy the .gpx files from the activities folder into your chosen GPX directory. (Note: If your bulk archive contains .fit.gz files instead of .gpx, you can convert them using gpsbabel or fitparse.)

