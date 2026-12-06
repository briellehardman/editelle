# Editelle

A static website with two studio entry points and a separate, local video editing engine. Creative Studio and Sales Studio currently use the same editor: neither automatically selects the strongest moments or makes product-specific editing decisions. Multiple unique outputs, platform-specific strategies, and revision history are not implemented. The other creation tools remain accessible through their existing direct URLs.

The video editor accepts MP4 and MOV files that your browser and FFmpeg can decode. It joins clips in the order shown and removes audio below -40 dB lasting at least 1.2 seconds, keeping up to 0.3 seconds around each cut. Clips with no audio or entirely silent audio are kept intact. This is a conservative audio-level heuristic, not speech recognition: quiet speech can still be trimmed, and background music can prevent silence detection. Review the result before downloading.

Smart mistake removal is on by default. Local speech recognition looks for high-confidence, separated English "um" and "uh" fillers and limited repeated or restarted words; it leaves ambiguous cases and expressions such as "uh-huh" intact. This is a conservative heuristic, not an understanding of a speaker's intent, and it can miss mistakes or make an unwanted cut. Review the preview. To restore all smart speech cuts, open **Editing options**, turn off **Smart mistake removal**, and create the video again from the same clips; silence removal still applies, and caption corrections must be made again. Other languages are left unchanged by smart mistake removal.

The export is an H.264/AAC MP4 (CRF 18, no watermark). The first clip in the chosen order determines the output dimensions and frame rate (up to 60 fps); other clips are fitted inside that frame.

**Customize my edit** uses a local Ollama model to interpret a limited set of instructions: reverse the order of all clips, turn captions or smart mistake removal on or off, and choose a caption style. It cannot yet interpret instructions about pacing, duration, footage content, hooks, selling angles, or multiple videos. Review the proposed plan before applying it: the model can miss or misunderstand requests, and only the listed changes will be made. Unsupported requests identified by the model are reported instead of applied.

To use custom instructions, install [Ollama](https://ollama.com/download) on the same computer. `./start.sh` starts it when needed and downloads `qwen2.5:7b` (about 4.7 GB) if missing. The first download needs internet and can take time; basic editing remains available while it runs. If the download fails, check `.tools/ollama-pull.log` and restart the app to retry. The editor sends the instruction text to Ollama on `127.0.0.1`; footage is not sent to the model. The automatic editing mode does not require Ollama, and inference runs locally.

Captions are on by default and can be turned off or set to Minimal, Bold, or Highlighted under **Editing options** before creating the video. Faster Whisper transcribes the edited audio locally, with word timestamps; captions are burned into both preview and download. After creating a captioned video, review and correct words in **Review captions**, then select **Update captions** before downloading. Each corrected box retains its original word timing; clearing a box removes that word. Recognition and timing can vary with speech, noise, and language, so review the result. If no speech is detected, the video is kept without captions and a warning is shown.

The first edit using captions or smart mistake removal downloads the free multilingual Faster Whisper `small` model (about 500 MB) from Hugging Face; an internet connection is needed for that download. The model is cached for later use. Video, audio, and transcript are not sent to the model provider. Speech processing runs on the CPU and can take time.

## Run locally

Install Python 3.9 or newer and FFmpeg with `ffmpeg`, `ffprobe`, the `libx264` encoder, and the `libass` subtitle filter available on your PATH. For example, on macOS with Homebrew, run `brew install ffmpeg`. Alternatively, place both executables in `.tools/` in this project.

From the project directory, start the app with:

```sh
./start.sh
```

The first run creates a virtual environment and installs the Python dependencies. Visit `http://127.0.0.1:8000`, upload up to 20 clips, and choose **Create My Video**. If Ollama is unavailable, choose **Automatic edit**. If the speech model is also unavailable, turn off both captions and smart mistake removal under **Editing options** to use basic joining and silence removal.

The service binds only to this computer. Clips are sent to the local service, not to a cloud API. Temporary input files are removed after processing. Captioned jobs retain an uncaptioned copy and word timestamps for corrections; these and the output are removed after one hour or when the service stops normally. Temporary audio/video and caption files are used during captioning. A forced shutdown may leave temporary files in the system temp directory. Download the MP4 to keep it. Clips and notes in the browser are cleared on reload. The local service accepts up to 20 clips and 2 GB per job.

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
