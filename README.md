# Editelle

A static website with a separate, local video editing engine. The other creation tools are coming soon.

The video editor accepts MP4 and MOV files that your browser and FFmpeg can decode. It joins clips in the order shown and removes audio below -40 dB lasting at least 1.2 seconds, keeping up to 0.3 seconds around each cut. Clips with no audio or entirely silent audio are kept intact. This is a conservative audio-level heuristic, not speech recognition: quiet speech can still be trimmed, and background music can prevent silence detection. Review the result before downloading.

The export is an H.264/AAC MP4 (CRF 18, no watermark). The first clip determines the output dimensions and frame rate (up to 60 fps); other clips are fitted inside that frame. The optional notes are not used by the engine yet.

## Run locally

Install Python 3.9 or newer and FFmpeg with `ffmpeg`, `ffprobe`, and the `libx264` encoder available on your PATH. For example, on macOS with Homebrew, run `brew install ffmpeg`. Alternatively, place both executables in `.tools/` in this project.

From the project directory, start the app with:

```sh
./start.sh
```

The first run creates a virtual environment and installs the Python dependencies. Visit `http://127.0.0.1:8000`, upload clips, and choose **Create My Video**.

The service binds only to this computer. Clips are sent to the local service, not to a cloud API. Temporary input files are removed after processing, and the output is removed after one hour or when the service stops normally. A forced shutdown may leave temporary files in the system temp directory. Download the MP4 to keep it. Clips and notes in the browser are cleared on reload. The local service accepts up to 20 clips and 2 GB per job.

The GitHub Pages site remains static. Its video editor connects to the same local service at `127.0.0.1:8000`; start the app on the device running the browser. If the engine is not running or the browser blocks local-network access, the page displays an unavailable message. Allow local-network access if your browser requests it, then use **Check connection**.

To run the editing tests:

```sh
PATH="$PWD/.tools:$PATH" .venv/bin/python -m unittest discover -s tests -v
```

## Build and deploy

Run `npm run build` with Node.js 22 installed. The resulting `dist/` folder contains only the static website; the Python service and FFmpeg are never deployed to GitHub Pages.

To deploy this repository:

1. In GitHub, open **Settings → Pages** and select **GitHub Actions** as the build and deployment source.
2. Commit and push the site and workflow to `main`. The **Deploy to GitHub Pages** workflow builds and publishes `dist/`. It can also be run manually from the Actions tab.
3. After the workflow succeeds, visit `https://briellehardman.github.io/editelle/` (unless a custom domain is configured).

This site uses static HTML, not Vite or client-side routing. Its relative page and stylesheet links work both at the local root and under the `/editelle/` repository path; no Vite base configuration is required.
