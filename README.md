# Editelle

A static website with two studio entry points and a separate, local video editing engine. Creative Studio joins footage in the chosen order. Sales Studio can plan a batch of product videos from shared local footage analysis. The other creation tools remain accessible through their existing direct URLs.

## Sales Studio

Choose a platform, one to five videos, and a separate length for each video (or let the AI decide). Upload up to 20 MP4 or MOV clips. **Keep my speech** retains speech in its original order, conservatively removes some long pauses and high-confidence "um" or "uh" fillers, and may exceed the requested length. It currently produces one video, without text-based footage revisions or variations. Speech recognition can miss words or mistakes, and a filler can be intentional: review the edit. Choose **Create highlights** for the existing AI-selected, reordered batch workflow, which can omit intended speech.

In highlight mode, Sales Studio transcribes each clip once, samples frames from candidate moments with a local vision model, and asks a local text model to select and order existing moments for each output. Both modes can add captions and do not generate dialogue, product claims, music, or effects.

Each video can be previewed and downloaded. In **Keep my speech**, use **Your video timeline** below the preview: choose a kept section, drag its handles outward into a removed gap and select **Update video**. The timeline shows the selected source clip; its playhead is approximate. Use the clip list to preview the original. Restoring footage re-renders the video and may make it longer. Corrected captions are retained for existing words, and newly restored words use the original transcription. Highlight edits can be revised with instructions or regenerated without uploading again. Undo restores the previous version; **Download all videos** downloads a ZIP. If the footage or model cannot produce a sufficiently different selection, fewer videos are created and the reason is shown. Requested lengths are approximate: edits use complete candidate moments rather than speeding up footage or cutting through recognized words, and a warning is shown when a target cannot be closely matched.

This is assistive editing, not a guarantee of engaging sales content. The vision model sees sampled frames, not every frame, and its descriptions and the speech transcript can be wrong. The diversity check compares selected source moments and opening moments; it cannot guarantee different selling angles or judge whether two shots look alike. Review every edit, product claim, caption, and cut before publishing. Custom instructions are limited to choosing and ordering existing footage; unsupported requests reported by the model are rejected, but the model can also misunderstand or miss instructions.

Sales Studio's **Create highlights** approach requires Ollama, the `qwen2.5:7b` text model and the `qwen2.5vl:3b` vision model. **Keep my speech** uses local speech recognition without Ollama or visual analysis. `./start.sh` attempts to download missing Ollama models; this may use about 8 GB of disk space and requires internet on first use. Frames and transcripts are sent only to Ollama on this computer. If AI is unavailable, the editor also offers a basic single-video edit without batch planning or duration targeting.

The video editor accepts MP4 and MOV files that FFmpeg can decode, including H.264 and HEVC. Clips upload one at a time without being read fully into browser memory; progress and individual retries are shown. Thumbnails are generated on the editing computer after upload. If the browser cannot play a source clip, a lower-resolution H.264 preview is generated without changing the original used for editing. Creative Studio joins clips in the order shown; Sales Studio can select and reorder moments. The engine removes audio below -40 dB lasting at least 1.2 seconds, keeping up to 0.3 seconds around each cut. Clips with no audio or entirely silent audio are kept intact. This audio-level heuristic can trim quiet speech, and background music can prevent silence detection. Sales Studio also protects recognized words from silence cuts. Review the result before downloading.

Smart mistake removal is on by default. Local speech recognition looks for high-confidence, separated English "um" and "uh" fillers and limited repeated or restarted words; it leaves ambiguous cases and expressions such as "uh-huh" intact. This is a conservative heuristic, not an understanding of a speaker's intent, and it can miss mistakes or make an unwanted cut. Review the preview. To restore all smart speech cuts, open **Editing options**, turn off **Smart mistake removal**, and create the video again from the same clips; silence removal still applies, and caption corrections must be made again. Other languages are left unchanged by smart mistake removal.

The export is an H.264/AAC MP4 (CRF 18, no watermark). Creative Studio uses the first clip in its final order for dimensions and frame rate; Sales Studio uses the first uploaded clip. Other clips are fitted inside that frame, and the frame rate is capped at 60 fps.

In Creative Studio, **Customize my edit** uses a local Ollama model to interpret a limited set of instructions: reverse the order of all clips, turn captions or smart mistake removal on or off, and choose a caption style. It cannot interpret instructions about pacing, duration, footage content, hooks, selling angles, or multiple videos. Review the proposed plan before applying it: the model can miss or misunderstand requests, and only the listed changes will be made. Unsupported requests identified by the model are reported instead of applied.

To use local AI, install [Ollama](https://ollama.com/download) on the same computer. `./start.sh` starts it when needed and downloads missing models. The first download needs internet and can take time; basic editing remains available while it runs. If the download fails, check `.tools/ollama-pull.log` and restart the app to retry. Creative Studio sends instruction text to Ollama on `127.0.0.1` but not footage; Sales Studio also sends sampled frames and transcripts to the same local service. Creative Studio's automatic editing mode does not require Ollama.

Captions are on by default and can be turned off or set to Minimal, Bold, or Highlighted under **Editing options** before creating the video. Faster Whisper transcribes speech locally, with word timestamps; captions are burned into both preview and download. After creating a captioned video, review and correct words in **Review captions**, then select **Update captions** before downloading. In Sales Studio, select a video first; a caption correction creates a new version that can be undone. Each corrected box retains its original word timing; clearing a box removes that word. Recognition and timing can vary with speech, noise, and language, so review the result. If no speech is detected, the video is kept without captions and a warning is shown.

The first edit using captions or smart mistake removal downloads the free multilingual Faster Whisper `small` model (about 500 MB) from Hugging Face; an internet connection is needed for that download. The model is cached for later use. Video, audio, and transcript are not sent to the model provider. Speech processing runs on the CPU and can take time.

## Run locally

Install Python 3.9 or newer and FFmpeg with `ffmpeg`, `ffprobe`, the `libx264` encoder, and the `libass` subtitle filter available on your PATH. For example, on macOS with Homebrew, run `brew install ffmpeg`. Alternatively, place both executables in `.tools/` in this project.

From the project directory, start the app with:

```sh
./start.sh
```

The first run creates a virtual environment and installs the Python dependencies. Visit `http://127.0.0.1:8000` and upload up to 20 clips. If Ollama is unavailable, Creative Studio's **Automatic edit** and Sales Studio's **Use basic single-video edit instead** remain available. If the speech model is also unavailable, turn off both captions and smart mistake removal under **Editing options** to use basic joining and silence removal.

The service binds only to this computer. Clips are sent to the local service, not to a cloud API. Uploaded clips remain available for reuse for one hour after the last operation or until the service stops normally. Creative Studio removes its job's inputs after processing. Sales Studio retains job inputs, analysis, outputs, and previous versions for revisions until one hour after the last operation or until the service stops normally. Captioned jobs retain an uncaptioned copy and word timestamps for corrections. Temporary audio/video and caption files are used during processing. A forced shutdown may leave temporary files in the system temp directory. Download videos to keep them. Clips and notes in the browser are cleared on reload. The local service accepts up to 20 clips and 2 GB per project. Keep the phone awake and the page open during uploads; a failed clip can be retried without reuploading completed clips.

### Private phone access with Tailscale

The GitHub Pages website cannot run the editing engine on an iPhone. `127.0.0.1` on a phone refers to the phone itself, not your computer. To use the full app remotely over a private HTTPS connection:

1. Install [Tailscale](https://tailscale.com/download) on your editing computer and iPhone, sign in, and connect both to the same tailnet. Enable MagicDNS and HTTPS certificates if Tailscale requests them.
2. On the computer, run `./start.sh`. It starts Ollama when available and detects the computer's Tailscale hostname when the Tailscale CLI is on PATH.
3. In a separate terminal, run `tailscale serve --bg 8000`. Open the HTTPS address it prints on your phone. The computer must remain awake and running Editelle.
4. If the app reports an invalid host, stop Editelle and restart it with `EDITELLE_TAILSCALE_HOST=your-computer.your-tailnet.ts.net ./start.sh`, substituting the exact hostname printed by Tailscale Serve. On macOS, ensure the Tailscale CLI is installed and on PATH.

Tailscale Serve is private to devices allowed by your tailnet access rules; those devices can use this unauthenticated app and access its temporary projects. Review those rules and avoid exposing it using Tailscale Funnel, port forwarding, or a public proxy. The backend must stay bound to `127.0.0.1`. To disable this Serve configuration, run `tailscale serve --https=443 off`. See [Tailscale Serve documentation](https://tailscale.com/docs/features/tailscale-serve).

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
