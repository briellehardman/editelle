const fileInput = document.querySelector('#video-files');
const dropZone = document.querySelector('#drop-zone');
const clipList = document.querySelector('#clip-list');
const clipCount = document.querySelector('#clip-count');
const totalDuration = document.querySelector('#total-duration');
const emptyClips = document.querySelector('#empty-clips');
const uploadStatus = document.querySelector('#upload-status');
const preview = document.querySelector('#video-preview');
const previewEmpty = document.querySelector('#preview-empty');
const previewInfo = document.querySelector('#preview-info');
const previewError = document.querySelector('#preview-error');
const createButton = document.querySelector('#create-video');
const engineStatus = document.querySelector('#engine-status');
const checkEngineButton = document.querySelector('#check-engine');
const progressBar = document.querySelector('#edit-progress');
const editStatus = document.querySelector('#edit-status');
const resultPanel = document.querySelector('#edited-result');
const durationSummary = document.querySelector('#duration-summary');
const resultWarnings = document.querySelector('#result-warnings');
const showEditedButton = document.querySelector('#show-edited');
const downloadVideo = document.querySelector('#download-video');
const captionsEnabled = document.querySelector('#captions-enabled');
const captionStyle = document.querySelector('#caption-style');
const smartMistakes = document.querySelector('#smart-mistakes');
const editModes = document.querySelectorAll('input[name="edit-mode"]');
const editNotes = document.querySelector('#edit-notes');
const customInstructions = document.querySelector('#custom-instructions');
const planReview = document.querySelector('#plan-review');
const planSummary = document.querySelector('#plan-summary');
const confirmPlan = document.querySelector('#confirm-plan');
const captionReview = document.querySelector('#caption-review');
const captionWords = document.querySelector('#caption-words');
const updateCaptionsButton = document.querySelector('#update-captions');
const captionReviewStatus = document.querySelector('#caption-review-status');
const engineUrl = location.hostname === 'briellehardman.github.io' ? 'http://127.0.0.1:8000' : location.origin;
const maxClips = 20;
const maxUploadBytes = 2 * 1024 * 1024 * 1024;
const isSales = new URLSearchParams(location.search).get('studio') === 'sales';
const salesOptions = document.querySelector('#sales-options');
const salesPlatform = document.querySelector('#sales-platform');
const salesSpeechMode = document.querySelector('#sales-speech-mode');
const salesSpeechHint = document.querySelector('#sales-speech-hint');
const salesAnalysisHint = document.querySelector('#sales-analysis-hint');
const salesCount = document.querySelector('#sales-count');
const salesDurations = document.querySelector('#sales-durations');
const salesResults = document.querySelector('#sales-results');
const salesResultsHeading = document.querySelector('#sales-results-heading');
const viewSalesResults = document.querySelector('#view-sales-results');
const salesVideoList = document.querySelector('#sales-video-list');
const salesWarnings = document.querySelector('#sales-warnings');
const salesDownloadAll = document.querySelector('#sales-download-all');
const salesBasicEdit = document.querySelector('#sales-basic-edit');
const salesTimeline = document.querySelector('#sales-timeline');
const salesTimelineHeading = document.querySelector('#sales-timeline-heading');
const timelineSegment = document.querySelector('#timeline-segment');
const timelineStart = document.querySelector('#timeline-start');
const timelineEnd = document.querySelector('#timeline-end');
const timelineStartTime = document.querySelector('#timeline-start-time');
const timelineEndTime = document.querySelector('#timeline-end-time');
const timelineApply = document.querySelector('#timeline-apply');
const timelineReset = document.querySelector('#timeline-reset');
const timelineStatus = document.querySelector('#timeline-status');
const timelineStrip = document.querySelector('#timeline-strip');
const timelineKept = document.querySelector('#timeline-kept');
const timelinePlayhead = document.querySelector('#timeline-playhead');
const timelineClipLabel = document.querySelector('#timeline-clip-label');
const timelineClipDuration = document.querySelector('#timeline-clip-duration');

if (isSales) {
  document.title = 'Sales Studio — Editelle';
  document.querySelector('#studio-name').textContent = 'Sales';
  document.querySelector('#studio-intro').textContent = 'For product, UGC, and sponsored footage.';
  const creativeNav = document.querySelector('#nav-creative');
  const salesNav = document.querySelector('#nav-sales');
  creativeNav.classList.remove('active');
  creativeNav.removeAttribute('aria-current');
  salesNav.classList.add('active');
  salesNav.setAttribute('aria-current', 'page');
  document.querySelector('#studio-limits').textContent = 'Local AI selects from your footage; results and caption accuracy should always be reviewed.';
  document.querySelector('#automatic-mode-label').textContent = 'Let AI decide';
  document.querySelector('#automatic-hint').textContent = 'Highlight batches require Ollama and local speech and vision models. Keep my speech uses local speech recognition instead.';
  document.querySelector('#custom-hint').textContent = 'Describe your desired footage selection or order. Set length, count, and captions with the controls. Music, added effects, invented claims, and speed changes are not supported. Review the result.';
  editNotes.placeholder = 'For example: begin with a product demonstration and keep the tone authentic.';
  salesOptions.hidden = false;
  createButton.innerHTML = 'Create My Videos <span aria-hidden="true">↗</span>';
}

const clips = [];
let selectedClip = null;
let importing = false;
let processing = false;
let engineAvailable = false;
let salesAvailable = false;
let speechPreservationAvailable = false;
let queueAvailable = false;
let uploadId = null;
let editedUrl = null;
let showingEdited = false;
let downloading = false;
let currentJobId = null;
let captionDirty = false;
let pendingPlan = null;
let salesJobId = null;
let salesSelectedNumber = null;
let timelineVideo = null;
let timelineIndex = 0;
let timelineDraft = null;
let selectionWarning = '';
let previewTimer = null;

function updateControls() {
  fileInput.disabled = processing;
  captionsEnabled.disabled = processing;
  smartMistakes.disabled = processing;
  editModes.forEach((mode) => { mode.disabled = processing; });
  editNotes.disabled = processing;
  confirmPlan.disabled = processing;
  captionStyle.disabled = processing || !captionsEnabled.checked;
  const uploadsReady = clips.length > 0 && clips.every((clip) => clip.status === 'ready');
  createButton.disabled = !engineAvailable || !queueAvailable || (isSales && (!salesAvailable || (salesSpeechMode.value === 'preserve' && !speechPreservationAvailable))) || !uploadsReady || importing || processing;
  updateCaptionsButton.disabled = processing || !captionDirty;
  captionWords.querySelectorAll('input').forEach((input) => { input.disabled = processing; });
  downloadVideo.setAttribute('aria-disabled', String(processing || captionDirty));
  salesOptions.querySelectorAll('select, input').forEach((input) => { input.disabled = processing; });
  salesVideoList.querySelectorAll('button, textarea').forEach((input) => { input.disabled = processing; });
  salesTimeline.querySelectorAll('select, button').forEach((input) => { input.disabled = processing; });
  updateTimelineApply();
  salesBasicEdit.disabled = processing || importing || !engineAvailable || !queueAvailable || !uploadsReady;
}

function clearPlan() {
  pendingPlan = null;
  planReview.hidden = true;
}

function invalidateResult(message = 'Clips changed. Create a new video to update your edit.') {
  clearPlan();
  if (!editedUrl && !salesJobId) return;
  editedUrl = null;
  currentJobId = null;
  salesJobId = null;
  salesSelectedNumber = null;
  salesResults.hidden = true;
  salesTimeline.hidden = true;
  timelineVideo = null;
  viewSalesResults.hidden = true;
  if (isSales) createButton.innerHTML = 'Create My Videos <span aria-hidden="true">↗</span>';
  salesVideoList.replaceChildren();
  captionDirty = false;
  resultPanel.hidden = true;
  captionReview.hidden = true;
  captionWords.replaceChildren();
  progressBar.hidden = true;
  editStatus.textContent = message;
  if (showingEdited) selectClip(clips[0] || null);
  updateControls();
}

function formatDuration(duration) {
  const seconds = Math.floor(duration);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = String(seconds % 60).padStart(2, '0');
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${remainder}` : `${minutes}:${remainder}`;
}

function formatExactDuration(duration) {
  const tenths = Math.round(duration * 10);
  const hours = Math.floor(tenths / 36000);
  const minutes = Math.floor((tenths % 36000) / 600);
  const seconds = ((tenths % 600) / 10).toFixed(1).padStart(4, '0');
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`;
}

function orientation(width, height) {
  return width === height ? 'Square' : width > height ? 'Landscape' : 'Portrait';
}

function selectClip(clip) {
  clearTimeout(previewTimer);
  selectedClip = clip;
  showingEdited = false;
  previewError.textContent = '';
  if (clip) {
    clip.previewTried = false;
    clip.needsPreview = false;
    preview.src = clip.url;
    preview.hidden = false;
    previewEmpty.hidden = true;
    previewInfo.textContent = clip.width
      ? `${clip.file.name} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`
      : clip.file.name;
  } else {
    preview.pause();
    preview.removeAttribute('src');
    preview.load();
    preview.hidden = true;
    previewEmpty.hidden = false;
    previewInfo.textContent = 'Select a clip to preview it.';
  }
}

function makeAction(label, text, disabled, action) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'clip-action';
  button.textContent = text;
  button.setAttribute('aria-label', label);
  button.title = label;
  button.disabled = disabled;
  button.addEventListener('click', action);
  return button;
}

function renderClips(focusClip, focusAction) {
  clipCount.textContent = `${clips.length} ${clips.length === 1 ? 'CLIP' : 'CLIPS'}`;
  totalDuration.textContent = `Total footage: ${formatDuration(clips.reduce((total, clip) => total + (clip.duration || 0), 0))}${clips.some((clip) => !clip.duration) ? ' (incomplete)' : ''}`;
  emptyClips.hidden = clips.length > 0;
  clipList.replaceChildren();

  clips.forEach((clip, index) => {
    const item = document.createElement('li');
    item.className = 'clip-item';
    const select = document.createElement('button');
    select.type = 'button';
    select.className = 'clip-select';
    select.setAttribute('aria-label', `Preview ${clip.file.name}`);
    select.setAttribute('aria-pressed', String(clip === selectedClip));

    const image = document.createElement('img');
    image.className = 'clip-thumbnail';
    image.loading = 'lazy';
    image.decoding = 'async';
    clip.imageElement = image;
    if (clip.status === 'ready') image.src = `${engineUrl}/api/uploads/${uploadId}/clips/${clip.id}/thumbnail`;
    image.alt = '';
    const details = document.createElement('span');
    details.className = 'clip-details';
    const name = document.createElement('strong');
    name.textContent = clip.file.name;
    const meta = document.createElement('span');
    clip.metaElement = meta;
    meta.textContent = clip.duration
      ? `${formatDuration(clip.duration)} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`
      : 'Waiting for video information';
    const status = document.createElement('span');
    clip.statusElement = status;
    details.append(name, meta, status);
    select.append(image, details);
    select.addEventListener('click', () => {
      if (selectedClip !== clip) selectClip(clip);
      renderClips(clip);
    });

    const actions = document.createElement('div');
    actions.className = 'clip-actions';
    actions.append(
      makeAction(`Move ${clip.file.name} earlier`, '↑', processing || importing || index === 0, () => {
        [clips[index - 1], clips[index]] = [clips[index], clips[index - 1]];
        invalidateResult();
        renderClips(clip, 0);
      }),
      makeAction(`Move ${clip.file.name} later`, '↓', processing || importing || index === clips.length - 1, () => {
        [clips[index + 1], clips[index]] = [clips[index], clips[index + 1]];
        invalidateResult();
        renderClips(clip, 1);
      }),
      makeAction(`Remove ${clip.file.name}`, '×', processing || importing, async () => {
        if (clip.status === 'ready') {
          try {
            await responseJson(await fetch(`${engineUrl}/api/uploads/${uploadId}/clips/${clip.id}`, { method: 'DELETE' }));
          } catch (error) {
            uploadStatus.textContent = `Could not remove ${clip.file.name}: ${error.message}`;
            return;
          }
        }
        clips.splice(index, 1);
        uploadStatus.textContent = 'Clip removed.';
        invalidateResult();
        if (selectedClip === clip) selectClip(clips[Math.min(index, clips.length - 1)] || null);
        URL.revokeObjectURL(clip.url);
        const nextClip = clips[Math.min(index, clips.length - 1)];
        renderClips(nextClip);
        updateControls();
        if (!nextClip) fileInput.focus();
      })
    );
    if (clip.status === 'failed') {
      const retry = makeAction(`Retry ${clip.file.name}`, 'Retry', processing || importing, () => {
        clip.status = 'queued';
        clip.error = '';
        renderClips();
        runUploadQueue();
      });
      retry.classList.add('clip-retry');
      actions.append(retry);
    }
    item.append(select, actions);
    clipList.append(item);
  });
  updateUploadProgress();

  if (focusClip) {
    const item = clipList.children[clips.indexOf(focusClip)];
    const action = item.querySelectorAll('.clip-action')[focusAction];
    (action && !action.disabled ? action : item.querySelector('.clip-select')).focus();
  }
}

function addFiles(files) {
  if (!files.length) return;
  if (processing) {
    uploadStatus.textContent = 'Please wait until your video has finished processing.';
    return;
  }
  if (files.length > maxClips - clips.length) {
    uploadStatus.textContent = `A project can contain at most ${maxClips} clips. Remove clips or choose fewer files; none were added.`;
    return;
  }
  if ([...clips.map((clip) => clip.file), ...files].reduce((total, file) => total + file.size, 0) > maxUploadBytes) {
    uploadStatus.textContent = 'A project can contain at most 2 GB of footage. Choose smaller clips or fewer files; none were added.';
    return;
  }
  const errors = [];
  let added = 0;
  for (const file of files) {
    if (!/\.(mp4|mov)$/i.test(file.name)) {
      errors.push(`${file.name}: Please choose an MP4 or MOV file.`);
      continue;
    }
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
    const clip = { id, file, url: URL.createObjectURL(file), status: 'queued', sent: 0 };
    invalidateResult();
    clips.push(clip);
    if (!selectedClip) selectClip(clip);
    added += 1;
  }
  selectionWarning = errors.join(' ');
  renderClips();
  if (added) runUploadQueue();
}

function updateUploadProgress() {
  totalDuration.textContent = `Total footage: ${formatDuration(clips.reduce((total, clip) => total + (clip.duration || 0), 0))}${clips.some((clip) => !clip.duration) ? ' (incomplete)' : ''}`;
  const total = clips.reduce((sum, clip) => sum + clip.file.size, 0);
  const sent = clips.reduce((sum, clip) => sum + (clip.status === 'ready' ? clip.file.size : clip.sent), 0);
  clips.forEach((clip) => {
    if (!clip.statusElement) return;
    const percent = clip.file.size ? Math.min(100, Math.floor(100 * clip.sent / clip.file.size)) : 0;
    clip.statusElement.textContent = clip.status === 'ready' ? 'Uploaded'
      : clip.status === 'uploading' ? (percent === 100 ? 'Checking video…' : `Uploading ${percent}%`)
      : clip.status === 'failed' ? `Upload failed: ${clip.error}` : 'Waiting to upload';
  });
  if (clips.length) {
    const failed = clips.filter((clip) => clip.status === 'failed').length;
    uploadStatus.textContent = `Upload: ${total ? Math.floor(100 * sent / total) : 0}%${failed ? ` · ${failed} failed; select Retry` : ''}${selectionWarning ? ` ${selectionWarning}` : ''}`;
  } else {
    uploadStatus.textContent = '';
  }
}

function sendClip(clip) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const extension = clip.file.name.split('.').pop().toLowerCase();
    let timer;
    const resetTimer = () => {
      clearTimeout(timer);
      timer = setTimeout(() => request.abort(), 120000);
    };
    request.open('POST', `${engineUrl}/api/uploads/${uploadId}/clips/${clip.id}?extension=${extension}`);
    request.setRequestHeader('Content-Type', 'application/octet-stream');
    request.upload.onprogress = (event) => {
      clip.sent = event.loaded;
      updateUploadProgress();
      resetTimer();
    };
    request.onload = () => {
      clearTimeout(timer);
      let data;
      try {
        data = JSON.parse(request.responseText);
      } catch {
        reject(new Error('The server returned an invalid response.'));
        return;
      }
      if (request.status < 200 || request.status >= 300) {
        const error = new Error(data.detail || 'The server could not accept this clip.');
        error.status = request.status;
        reject(error);
      } else {
        resolve(data);
      }
    };
    request.onerror = () => { clearTimeout(timer); reject(new Error('Connection interrupted.')); };
    request.onabort = () => { clearTimeout(timer); reject(new Error('Upload stalled.')); };
    resetTimer();
    request.send(clip.file);
  });
}

async function runUploadQueue() {
  if (importing || processing || !clips.some((clip) => clip.status === 'queued')) return;
  if (!engineAvailable || !queueAvailable) {
    uploadStatus.textContent = 'Connect to the updated editing engine to upload your clips.';
    return;
  }
  importing = true;
  updateControls();
  renderClips();
  try {
    if (!uploadId) {
      const session = await responseJson(await fetch(`${engineUrl}/api/uploads`, { method: 'POST', body: '' }));
      uploadId = session.id;
    }
    while (clips.some((clip) => clip.status === 'queued')) {
      const clip = clips.find((item) => item.status === 'queued');
      clip.status = 'uploading';
      clip.sent = 0;
      updateUploadProgress();
      try {
        const info = await sendClip(clip);
        Object.assign(clip, info, { status: 'ready', sent: clip.file.size });
        clip.metaElement.textContent = `${formatDuration(clip.duration)} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`;
        clip.imageElement.src = `${engineUrl}/api/uploads/${uploadId}/clips/${clip.id}/thumbnail`;
        if (selectedClip === clip) {
          previewInfo.textContent = `${clip.file.name} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`;
          if (clip.needsPreview) useCompatiblePreview(clip);
        }
      } catch (error) {
        clip.status = 'failed';
        clip.sent = 0;
        clip.error = error.message;
        if (error.status === 404) {
          uploadId = null;
          clips.forEach((item) => {
            item.status = 'failed';
            item.sent = 0;
            item.error = 'Session expired; retry each clip.';
          });
        }
      }
      updateUploadProgress();
    }
  } catch (error) {
    clips.filter((clip) => clip.status === 'queued').forEach((clip) => {
      clip.status = 'failed';
      clip.error = `Could not connect: ${error.message}`;
    });
  } finally {
    importing = false;
    renderClips();
    updateControls();
  }
}

fileInput.addEventListener('change', () => {
  const files = Array.from(fileInput.files);
  fileInput.value = '';
  addFiles(files);
});

dropZone.addEventListener('dragover', (event) => {
  event.preventDefault();
  dropZone.classList.add('is-dragging');
});
dropZone.addEventListener('dragleave', (event) => {
  if (!dropZone.contains(event.relatedTarget)) dropZone.classList.remove('is-dragging');
});
dropZone.addEventListener('drop', (event) => {
  event.preventDefault();
  dropZone.classList.remove('is-dragging');
  addFiles(Array.from(event.dataTransfer.files));
});
window.addEventListener('dragover', (event) => {
  if (event.dataTransfer.types.includes('Files')) event.preventDefault();
});
window.addEventListener('drop', (event) => {
  if (event.dataTransfer.types.includes('Files')) event.preventDefault();
});
function useCompatiblePreview(clip) {
  if (selectedClip !== clip || clip.previewTried || clip.status !== 'ready') return;
  clip.previewTried = true;
  previewError.textContent = 'Preparing a compatible preview. The original video is preserved for editing.';
  preview.src = `${engineUrl}/api/uploads/${uploadId}/clips/${clip.id}/preview`;
  previewTimer = setTimeout(() => {
    if (selectedClip === clip && preview.readyState < 1) {
      previewError.textContent = 'The compatible preview took too long. You can still create your video.';
    }
  }, 600000);
}

preview.addEventListener('loadedmetadata', () => {
  clearTimeout(previewTimer);
  if (selectedClip && selectedClip.previewTried) previewError.textContent = '';
});
preview.addEventListener('error', () => {
  if ((selectedClip || showingEdited) && preview.getAttribute('src')) {
    if (selectedClip && !selectedClip.previewTried) {
      selectedClip.needsPreview = true;
      previewError.textContent = 'A compatible preview will be prepared after upload.';
      useCompatiblePreview(selectedClip);
    } else {
      clearTimeout(previewTimer);
      previewError.textContent = 'This video could not be played. Try downloading it or using another browser.';
    }
  }
});

async function checkEngine() {
  engineStatus.textContent = 'Checking the local editing engine…';
  checkEngineButton.hidden = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(`${engineUrl}/api/health`, { signal: controller.signal });
    if (!response.ok) throw new Error('The local editing engine is not ready.');
    const health = await response.json();
    engineAvailable = true;
    salesAvailable = health.sales_batches === true;
    queueAvailable = health.queued_uploads === true;
    speechPreservationAvailable = health.speech_preservation === true;
    if (!queueAvailable || (isSales && !salesAvailable)) {
      engineStatus.textContent = 'Restart Editelle on the computer to enable the updated upload system.';
      salesBasicEdit.hidden = true;
      checkEngineButton.hidden = false;
    } else if (isSales && !speechPreservationAvailable) {
      engineStatus.textContent = 'Restart Editelle on the computer to enable Keep my speech.';
      salesBasicEdit.hidden = true;
      checkEngineButton.hidden = false;
    } else {
      engineStatus.textContent = 'Local editing engine connected.';
      salesBasicEdit.hidden = true;
    }
  } catch {
    engineAvailable = false;
    engineStatus.textContent = 'Editing engine unavailable. Start Editelle on your computer and open its private Tailscale address on your phone.';
    checkEngineButton.hidden = false;
  } finally {
    clearTimeout(timer);
    updateControls();
    if (engineAvailable && queueAvailable) runUploadQueue();
  }
}

async function responseJson(response) {
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.detail || 'The editing engine could not complete the request.');
    error.status = response.status;
    throw error;
  }
  return data;
}

async function submitQueuedJob(form) {
  try {
    return await responseJson(await fetch(`${engineUrl}/api/jobs`, { method: 'POST', body: form }));
  } catch (error) {
    if (error.status === 404) {
      uploadId = null;
      clips.forEach((clip) => {
        clip.status = 'failed';
        clip.sent = 0;
        clip.error = 'Session expired; retry this clip.';
      });
      renderClips();
    }
    throw error;
  }
}

function showEdited() {
  if (!editedUrl) return;
  selectedClip = null;
  showingEdited = true;
  previewError.textContent = '';
  preview.src = editedUrl;
  preview.hidden = false;
  previewEmpty.hidden = true;
  previewInfo.textContent = 'Edited video';
  renderClips();
}

function renderCaptionWords(words) {
  captionWords.replaceChildren();
  words.forEach((word, index) => {
    const label = document.createElement('label');
    const time = document.createElement('span');
    const input = document.createElement('input');
    time.textContent = formatExactDuration(word.start);
    input.type = 'text';
    input.maxLength = 200;
    input.value = word.text.trim();
    input.setAttribute('aria-label', `Caption word ${index + 1} at ${time.textContent}`);
    input.addEventListener('input', () => {
      captionDirty = true;
      captionReviewStatus.textContent = 'Changes are not in the preview or download yet. Select Update captions.';
      updateControls();
    });
    label.append(time, input);
    captionWords.append(label);
  });
  captionReview.hidden = words.length === 0;
  captionReviewStatus.textContent = '';
  captionDirty = false;
  updateControls();
}

async function waitForJob(jobId) {
  let result;
  do {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      result = await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}`, { signal: controller.signal }));
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The connection timed out. The video may still be processing on your computer.');
      throw error;
    } finally {
      clearTimeout(timer);
    }
    progressBar.value = result.progress;
    editStatus.textContent = `${result.stage} · ${Math.round(result.progress)}%`;
    if (result.status === 'failed') throw new Error(result.error);
    if (result.status !== 'complete') await new Promise((resolve) => setTimeout(resolve, 750));
  } while (result.status !== 'complete');
  if (result.caption_error) throw new Error(result.caption_error);
  return result;
}

function setEditedResult(jobId, result) {
  if (!Array.isArray(result.words) || !Number.isInteger(result.caption_revision) || !Number.isInteger(result.mistakes_removed)
      || typeof result.smart_mistakes_used !== 'boolean' || !Array.isArray(result.applied_instructions)) {
    throw new Error('The local editing engine needs an update. Restart Editelle and create your video again.');
  }
  currentJobId = jobId;
  editedUrl = `${engineUrl}/api/jobs/${jobId}/video?revision=${result.caption_revision}`;
  durationSummary.textContent = `Original: ${formatExactDuration(result.original_duration)}  ·  Edited: ${formatExactDuration(result.edited_duration)}`;
  const mistakes = result.smart_mistakes_used
    ? `${result.mistakes_removed} ${result.mistakes_removed === 1 ? 'speech edit' : 'speech edits'} made. Review the result; turn off smart mistake removal and create again to restore them.`
    : '';
  const instructions = result.applied_instructions.length ? `Applied: ${result.applied_instructions.join(', ')}.` : '';
  resultWarnings.textContent = [instructions, mistakes, ...result.warnings].filter(Boolean).join(' ');
  downloadVideo.href = `${editedUrl}&download=true`;
  resultPanel.hidden = false;
  renderCaptionWords(result.words);
  showEdited();
}

function updateSalesDurations() {
  const count = Number(salesCount.value);
  while (salesDurations.children.length > count) salesDurations.lastElementChild.remove();
  while (salesDurations.children.length < count) {
    const number = salesDurations.children.length + 1;
    const wrapper = document.createElement('div');
    const label = document.createElement('label');
    const select = document.createElement('select');
    const customLabel = document.createElement('label');
    const custom = document.createElement('input');
    select.id = `sales-duration-${number}`;
    label.htmlFor = select.id;
    label.textContent = `Video ${number} length`;
    [
      ['', 'Let AI decide'], ['15', '15 seconds'], ['30', '30 seconds'], ['45', '45 seconds'],
      ['60', '1 minute'], ['120', '2 minutes'], ['custom', 'Custom duration'],
    ].forEach(([value, text]) => select.add(new Option(text, value)));
    custom.type = 'number';
    custom.min = '1';
    custom.max = '3600';
    custom.step = '1';
    custom.placeholder = 'Seconds (1–3,600)';
    custom.setAttribute('aria-label', `Video ${number} custom duration in seconds`);
    customLabel.textContent = 'Custom length in seconds';
    customLabel.hidden = true;
    customLabel.append(custom);
    select.addEventListener('change', () => { customLabel.hidden = select.value !== 'custom'; });
    wrapper.append(label, select, customLabel);
    salesDurations.append(wrapper);
  }
}

function requestedSalesDurations() {
  return Array.from(salesDurations.children, (wrapper) => {
    const select = wrapper.querySelector('select');
    if (!select.value) return null;
    if (select.value !== 'custom') return Number(select.value);
    const input = wrapper.querySelector('input');
    const value = Number(input.value);
    if (!input.value || !Number.isInteger(value) || value < 1 || value > 3600) {
      input.focus();
      throw new Error('Enter a custom duration between 1 and 3,600 seconds.');
    }
    return value;
  });
}

function loadSalesPreview(jobId, video) {
  salesSelectedNumber = video.number;
  selectedClip = null;
  showingEdited = true;
  previewError.textContent = '';
  preview.src = `${engineUrl}/api/jobs/${jobId}/sales/${video.number}/video?v=${video.version}`;
  preview.hidden = false;
  previewEmpty.hidden = true;
  previewInfo.textContent = `Video ${video.number} · ${formatExactDuration(video.duration)}`;
}

function showSalesVideo(jobId, video, scrollToPreview = false) {
  if (captionDirty) {
    captionReviewStatus.textContent = 'Update your caption changes before switching videos.';
    return false;
  }
  if (!processing && timelineHasChanges()) {
    timelineStatus.textContent = 'Update the video or reset the handles before switching previews.';
    return false;
  }
  loadSalesPreview(jobId, video);
  renderSalesTimeline(video);
  renderCaptionWords(video.words);
  renderClips();
  if (scrollToPreview) preview.scrollIntoView({ block: 'center' });
  return true;
}

function updateTimelineApply() {
  const segment = timelineVideo?.segments?.[timelineIndex];
  const changed = timelineHasChanges();
  timelineApply.disabled = processing || !changed;
  timelineReset.disabled = processing || !changed;
  timelineStart.disabled = processing || !segment || segment.min_start >= segment.start;
  timelineEnd.disabled = processing || !segment || segment.max_end <= segment.end;
}

function timelineHasChanges() {
  const segment = timelineVideo?.segments?.[timelineIndex];
  return Boolean(segment && timelineDraft &&
    (timelineDraft.start < segment.start || timelineDraft.end > segment.end));
}

function timelineDuration(segment) {
  return Math.max(...timelineVideo.segments.filter((item) => item.clip === segment.clip).map((item) => item.max_end));
}

function updateTimelineVisual() {
  const segment = timelineVideo.segments[timelineIndex];
  const duration = timelineDuration(segment);
  const percent = (time) => `${100 * time / duration}%`;
  const kept = timelineKept.querySelector(`[data-segment="${timelineIndex}"]`);
  kept.style.left = percent(timelineDraft.start);
  kept.style.width = percent(timelineDraft.end - timelineDraft.start);
  [[timelineStart, 'start', segment.min_start, segment.start], [timelineEnd, 'end', segment.end, segment.max_end]]
    .forEach(([handle, edge, min, max]) => {
      handle.style.left = percent(timelineDraft[edge]);
      handle.setAttribute('aria-valuemin', min);
      handle.setAttribute('aria-valuemax', max);
      handle.setAttribute('aria-valuenow', timelineDraft[edge]);
      handle.setAttribute('aria-valuetext', formatExactDuration(timelineDraft[edge]));
    });
  timelineStartTime.textContent = formatExactDuration(timelineDraft.start);
  timelineEndTime.textContent = formatExactDuration(timelineDraft.end);
  updateTimelineApply();
}

function updateTimelinePlayhead() {
  if (!timelineVideo || salesTimeline.hidden || !showingEdited || salesSelectedNumber !== timelineVideo.number) {
    timelinePlayhead.hidden = true;
    return;
  }
  let offset = 0;
  const current = preview.currentTime;
  const visible = timelineVideo.segments[timelineIndex];
  for (const segment of timelineVideo.segments) {
    const length = segment.end - segment.start;
    if (current >= offset && current < offset + length) {
      timelinePlayhead.hidden = segment.clip !== visible.clip;
      if (!timelinePlayhead.hidden) {
        timelinePlayhead.style.left = `${100 * (segment.start + current - offset) / timelineDuration(segment)}%`;
      }
      return;
    }
    offset += length;
  }
  timelinePlayhead.hidden = true;
}

function seekTimelineSegment(index) {
  if (!showingEdited || salesSelectedNumber !== timelineVideo.number) {
    loadSalesPreview(salesJobId, timelineVideo);
    renderClips();
  }
  const time = timelineVideo.segments.slice(0, index).reduce((total, segment) => total + segment.end - segment.start, 0);
  const source = preview.src;
  const seek = () => { if (preview.src === source) preview.currentTime = time; };
  if (preview.readyState >= 1) seek();
  else preview.addEventListener('loadedmetadata', seek, { once: true });
}

function selectTimelineSegment(index, discardChanges = false) {
  if (!discardChanges && timelineHasChanges()) {
    if (index !== timelineIndex) {
      timelineSegment.value = timelineIndex;
      timelineStatus.textContent = 'Update the video or reset the handles before choosing another section.';
      return false;
    }
    return true;
  }
  timelineIndex = index;
  timelineSegment.value = index;
  const selected = timelineVideo.segments[index];
  timelineDraft = { start: selected.start, end: selected.end };
  const duration = timelineDuration(selected);
  timelineClipLabel.textContent = `Clip ${selected.clip}`;
  timelineClipDuration.textContent = formatExactDuration(duration);
  timelineKept.replaceChildren();
  timelineVideo.segments.forEach((segment, position) => {
    if (segment.clip !== selected.clip) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.segment = position;
    button.style.left = `${100 * segment.start / duration}%`;
    button.style.width = `${100 * (segment.end - segment.start) / duration}%`;
    button.setAttribute('aria-label', `Select clip ${segment.clip} section ${formatExactDuration(segment.start)} to ${formatExactDuration(segment.end)}`);
    button.setAttribute('aria-pressed', String(position === index));
    button.disabled = processing;
    button.addEventListener('click', () => {
      if (selectTimelineSegment(position)) seekTimelineSegment(position);
    });
    timelineKept.append(button);
  });
  timelineStatus.textContent = '';
  updateTimelineVisual();
  updateTimelinePlayhead();
  return true;
}

function renderSalesTimeline(video) {
  timelineVideo = video;
  timelineDraft = null;
  timelineIndex = 0;
  salesTimeline.hidden = !Array.isArray(video.segments) || !video.segments.length;
  timelineStatus.textContent = '';
  timelineSegment.replaceChildren();
  if (salesTimeline.hidden) return;
  video.segments.forEach((segment, index) => {
    const option = document.createElement('option');
    option.value = index;
    option.textContent = `Clip ${segment.clip} · ${formatExactDuration(segment.start)}–${formatExactDuration(segment.end)}`;
    timelineSegment.append(option);
  });
  selectTimelineSegment(0);
}

timelineSegment.addEventListener('change', () => {
  const index = Number(timelineSegment.value);
  if (selectTimelineSegment(index)) seekTimelineSegment(index);
});
preview.addEventListener('timeupdate', updateTimelinePlayhead);
preview.addEventListener('emptied', updateTimelinePlayhead);
timelineReset.addEventListener('click', () => selectTimelineSegment(timelineIndex, true));

function moveTimelineEdge(edge, position) {
  const segment = timelineVideo.segments[timelineIndex];
  const min = edge === 'start' ? segment.min_start : segment.end;
  const max = edge === 'start' ? segment.start : segment.max_end;
  timelineDraft[edge] = Math.max(min, Math.min(max, position));
  updateTimelineVisual();
}

[[timelineStart, 'start'], [timelineEnd, 'end']].forEach(([handle, edge]) => {
  let drag = null;
  handle.addEventListener('pointerdown', (event) => {
    if (processing || event.button !== 0) return;
    event.preventDefault();
    drag = { id: event.pointerId, x: event.clientX, original: timelineDraft[edge] };
    handle.setPointerCapture(event.pointerId);
  });
  handle.addEventListener('pointermove', (event) => {
    if (!drag || drag.id !== event.pointerId) return;
    const width = timelineStrip.getBoundingClientRect().width;
    if (width > 0) moveTimelineEdge(edge, drag.original + (event.clientX - drag.x) * timelineDuration(timelineVideo.segments[timelineIndex]) / width);
  });
  handle.addEventListener('pointerup', (event) => {
    if (drag?.id === event.pointerId) drag = null;
  });
  handle.addEventListener('pointercancel', (event) => {
    if (drag?.id === event.pointerId) {
      moveTimelineEdge(edge, drag.original);
      drag = null;
    }
  });
  handle.addEventListener('keydown', (event) => {
    const step = event.shiftKey ? 1 : .1;
    if (['ArrowLeft', 'ArrowDown', 'ArrowRight', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const segment = timelineVideo.segments[timelineIndex];
      const min = edge === 'start' ? segment.min_start : segment.end;
      const max = edge === 'start' ? segment.start : segment.max_end;
      const value = event.key === 'Home' ? min : event.key === 'End' ? max
        : timelineDraft[edge] + (['ArrowLeft', 'ArrowDown'].includes(event.key) ? -step : step);
      moveTimelineEdge(edge, value);
    }
  });
});
timelineApply.addEventListener('click', async () => {
  if (captionDirty) {
    timelineStatus.textContent = 'Update your caption changes before restoring footage.';
    return;
  }
  const number = timelineVideo.number;
  const segment = timelineIndex;
  const { start, end } = timelineDraft;
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  timelineStatus.textContent = 'Restoring footage and updating your video…';
  try {
    await responseJson(await fetch(`${engineUrl}/api/jobs/${salesJobId}/sales/${number}/restore`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ segment, start, end }),
    }));
    const result = await waitForJob(salesJobId);
    if (result.operation_error) throw new Error(result.operation_error);
    displaySalesResults(salesJobId, result, number);
    selectTimelineSegment(segment);
    seekTimelineSegment(segment);
    timelineStatus.textContent = 'Footage restored. Preview your video or undo the change below.';
  } catch (error) {
    progressBar.hidden = true;
    timelineStatus.textContent = error instanceof TypeError ? 'Could not reach the local editing engine.' : error.message;
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
});

function showSalesResults() {
  salesResults.scrollIntoView({ block: 'start' });
  salesResultsHeading.focus({ preventScroll: true });
}

function displaySalesResults(jobId, result, selectedNumber = null) {
  if (!Array.isArray(result.videos) || !result.videos.length || !Array.isArray(result.warnings)) {
    throw new Error('The local editing engine returned an invalid batch. Restart Editelle and try again.');
  }
  salesJobId = jobId;
  currentJobId = null;
  editedUrl = null;
  resultPanel.hidden = true;
  captionReview.hidden = true;
  salesVideoList.replaceChildren();
  salesWarnings.textContent = result.warnings.join(' ');
  result.videos.forEach((video) => {
    const card = document.createElement('article');
    card.className = 'sales-video';
    const title = document.createElement('h4');
    title.textContent = `Video ${video.number} · ${formatExactDuration(video.duration)}`;
    const approach = document.createElement('p');
    approach.className = 'notes-hint';
    approach.textContent = result.speech_mode === 'preserve'
      ? 'Speech-preserving edit to review'
      : `AI approach to review: ${video.approach}`;
    const warning = document.createElement('p');
    warning.className = 'notes-hint';
    warning.textContent = video.warnings.join(' ');
    const previewButton = document.createElement('button');
    previewButton.type = 'button';
    previewButton.className = 'editor-secondary';
    previewButton.textContent = 'Preview';
    previewButton.addEventListener('click', () => showSalesVideo(jobId, video, true));
    const download = document.createElement('a');
    download.className = 'button button-dark';
    download.textContent = 'Download MP4 ↓';
    download.href = `${engineUrl}/api/jobs/${jobId}/sales/${video.number}/video?download=true&v=${video.version}`;
    download.download = `editelle-sales-${video.number}.mp4`;
    download.addEventListener('click', preventUnappliedDownload);
    const revision = document.createElement('textarea');
    revision.rows = 2;
    revision.maxLength = 2000;
    revision.placeholder = 'Describe a change to this video';
    revision.setAttribute('aria-label', `Changes for video ${video.number}`);
    const revise = document.createElement('button');
    revise.type = 'button';
    revise.className = 'editor-secondary';
    revise.textContent = 'Apply change';
    revise.addEventListener('click', () => reviseSalesVideo(jobId, video.number, revision.value.trim(), false));
    const regenerate = document.createElement('button');
    regenerate.type = 'button';
    regenerate.className = 'editor-secondary';
    regenerate.textContent = 'Regenerate';
    regenerate.addEventListener('click', () => reviseSalesVideo(jobId, video.number, '', true));
    const undo = document.createElement('button');
    undo.type = 'button';
    undo.className = 'editor-secondary';
    undo.textContent = 'Undo last change';
    undo.hidden = !video.can_undo;
    undo.addEventListener('click', () => undoSalesVideo(jobId, video.number));
    const actions = document.createElement('div');
    actions.className = 'sales-actions';
    actions.append(previewButton, download);
    if (Array.isArray(video.segments) && video.segments.length) {
      const editTimeline = document.createElement('button');
      editTimeline.type = 'button';
      editTimeline.className = 'editor-secondary';
      editTimeline.textContent = 'Edit timeline ↑';
      editTimeline.addEventListener('click', () => {
        if (showSalesVideo(jobId, video)) {
          salesTimeline.scrollIntoView({ block: 'start' });
          salesTimelineHeading.focus({ preventScroll: true });
        }
      });
      actions.append(editTimeline);
    }
    if (result.speech_mode !== 'preserve') actions.append(regenerate);
    actions.append(undo);
    card.append(title, approach, warning, actions);
    if (result.speech_mode !== 'preserve') card.append(revision, revise);
    salesVideoList.append(card);
  });
  salesDownloadAll.href = `${engineUrl}/api/jobs/${jobId}/sales/download`;
  salesResults.hidden = false;
  viewSalesResults.hidden = false;
  createButton.innerHTML = 'Create another batch <span aria-hidden="true">↗</span>';
  showSalesVideo(jobId, result.videos.find((video) => video.number === selectedNumber) || result.videos[0]);
}

async function createSalesBatch(instructions) {
  if (timelineHasChanges()) {
    timelineStatus.textContent = 'Update the video or reset the handles before creating another batch.';
    return;
  }
  if (captionDirty) {
    captionReviewStatus.textContent = 'Update your caption changes before creating another batch.';
    return;
  }
  let durations;
  try {
    durations = requestedSalesDurations();
  } catch (error) {
    editStatus.textContent = error.message;
    return;
  }
  if (salesSpeechMode.value === 'preserve' && instructions) {
    editStatus.textContent = 'Custom footage instructions require Create highlights. Keep my speech preserves the original speaking order.';
    return;
  }
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  editStatus.textContent = 'Starting your edit using your uploaded clips…';
  salesBasicEdit.hidden = true;
  try {
    const form = new FormData();
    form.append('upload_id', uploadId);
    form.append('clip_ids', JSON.stringify(clips.map((clip) => clip.id)));
    form.append('studio', 'sales');
    form.append('platform', salesPlatform.value);
    form.append('speech_mode', salesSpeechMode.value);
    form.append('durations', JSON.stringify(durations));
    form.append('instructions', instructions);
    form.append('captions', String(captionsEnabled.checked));
    form.append('caption_style', captionStyle.value);
    form.append('smart_mistakes', String(smartMistakes.checked));
    const job = await submitQueuedJob(form);
    const result = await waitForJob(job.id);
    displaySalesResults(job.id, result);
    editStatus.textContent = 'Your videos are ready. Preview or download them above.';
    showSalesResults();
  } catch (error) {
    progressBar.hidden = true;
    editStatus.textContent = error instanceof TypeError
      ? 'Editing engine unavailable. Check that the local app is running and try again.'
      : error.message;
    salesBasicEdit.hidden = false;
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
}

async function reviseSalesVideo(jobId, number, instructions, regenerate) {
  if (captionDirty) {
    captionReviewStatus.textContent = 'Update your caption changes before revising a video.';
    return;
  }
  if (!regenerate && !instructions) {
    editStatus.textContent = 'Describe the change you would like first.';
    return;
  }
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  try {
    await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}/sales/${number}/revise`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ instructions, regenerate }),
    }));
    const result = await waitForJob(jobId);
    if (result.operation_error) throw new Error(result.operation_error);
    displaySalesResults(jobId, result, number);
  } catch (error) {
    progressBar.hidden = true;
    editStatus.textContent = error instanceof TypeError ? 'Could not reach the local editing engine.' : error.message;
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
}

async function undoSalesVideo(jobId, number) {
  if (timelineHasChanges()) {
    timelineStatus.textContent = 'Update the video or reset the handles before undoing.';
    return;
  }
  if (captionDirty) {
    captionReviewStatus.textContent = 'Update your caption changes before restoring a version.';
    return;
  }
  processing = true;
  updateControls();
  try {
    await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}/sales/${number}/undo`, { method: 'POST', body: '' }));
    const result = await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}`));
    displaySalesResults(jobId, result, number);
    editStatus.textContent = 'Previous version restored.';
  } catch (error) {
    editStatus.textContent = error instanceof TypeError ? 'Could not reach the local editing engine.' : error.message;
  } finally {
    processing = false;
    updateControls();
  }
}

if (isSales) {
  updateSalesDurations();
  salesCount.addEventListener('change', updateSalesDurations);
  salesSpeechMode.addEventListener('change', () => {
    salesSpeechHint.textContent = salesSpeechMode.value === 'preserve'
      ? 'Keeps speech in its original order, removing some long pauses and confident filler words. The video may exceed your chosen length. Currently creates one video.'
      : 'AI can select and rearrange moments for multiple videos. Review the result: intended speech may be omitted.';
    salesAnalysisHint.textContent = salesSpeechMode.value === 'preserve'
      ? 'Speech is transcribed locally; this approach does not analyze video frames. Review every edit because recognition can be inaccurate.'
      : 'The AI samples video frames and transcribes speech locally. Review every edit: recognition and visual descriptions can be inaccurate.';
    updateControls();
  });
  viewSalesResults.addEventListener('click', showSalesResults);
  salesBasicEdit.addEventListener('click', () => {
    if (timelineHasChanges()) {
      timelineStatus.textContent = 'Update the video or reset the handles before starting another edit.';
      return;
    }
    salesResults.hidden = true;
    salesTimeline.hidden = true;
    timelineVideo = null;
    salesJobId = null;
    viewSalesResults.hidden = true;
    createButton.innerHTML = 'Create My Videos <span aria-hidden="true">↗</span>';
    createVideo(null);
  });
}

createButton.addEventListener('click', async () => {
  const custom = document.querySelector('input[name="edit-mode"]:checked').value === 'custom';
  if (custom && !editNotes.value.trim()) {
    editStatus.textContent = 'Enter your editing instructions first.';
    editNotes.focus();
    return;
  }
  if (isSales) {
    await createSalesBatch(custom ? editNotes.value.trim() : '');
    return;
  }
  if (!custom) {
    await createVideo(null);
    return;
  }
  processing = true;
  pendingPlan = null;
  planReview.hidden = true;
  editStatus.textContent = 'Understanding your instructions locally…';
  updateControls();
  renderClips();
  try {
    const plan = await responseJson(await fetch(`${engineUrl}/api/plan`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ instructions: editNotes.value.trim() }),
    }));
    const changes = [];
    if (plan.order === 'reverse') changes.push('Reverse all clips');
    if (plan.captions !== 'unchanged') changes.push(`Turn captions ${plan.captions}`);
    if (plan.caption_style !== 'unchanged') changes.push(`Use ${plan.caption_style} captions`);
    if (plan.smart_mistakes !== 'unchanged') changes.push(`Turn smart mistake removal ${plan.smart_mistakes}`);
    if (!changes.length) throw new Error('No supported edit was identified. Try a more specific instruction.');
    if (plan.order === 'reverse' && clips.length < 2) throw new Error('At least two clips are needed to reverse their order.');
    if (plan.caption_style !== 'unchanged' && (plan.captions === 'off' || (plan.captions === 'unchanged' && !captionsEnabled.checked))) {
      throw new Error('Turn captions on to use a caption style.');
    }
    pendingPlan = plan;
    planSummary.textContent = `Proposed changes: ${changes.join('; ')}.`;
    planReview.hidden = false;
    editStatus.textContent = 'Review the proposed changes before creating your video.';
  } catch (error) {
    editStatus.textContent = error instanceof TypeError
      ? 'Editing engine unavailable. Check that the local app is running and try again.'
      : error.message;
    if (/Ollama|local AI model/i.test(editStatus.textContent)) {
      editStatus.textContent += ' For basic editing, choose Automatic edit.';
    }
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
});

confirmPlan.addEventListener('click', () => {
  if (!pendingPlan) return;
  const plan = pendingPlan;
  pendingPlan = null;
  planReview.hidden = true;
  createVideo(plan);
});

async function createVideo(plan) {
  if (clips.length > maxClips) {
    editStatus.textContent = `Please choose ${maxClips} clips or fewer for each video.`;
    return;
  }
  processing = true;
  updateControls();
  renderClips();
  resultPanel.hidden = true;
  captionReview.hidden = true;
  captionWords.replaceChildren();
  currentJobId = null;
  captionDirty = false;
  editedUrl = null;
  if (showingEdited) selectClip(clips[0] || null);
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  editStatus.textContent = 'Sending clips to the local engine…';
  try {
    const form = new FormData();
    form.append('upload_id', uploadId);
    form.append('clip_ids', JSON.stringify(clips.map((clip) => clip.id)));
    form.append('captions', String(captionsEnabled.checked));
    form.append('caption_style', captionStyle.value);
    form.append('smart_mistakes', String(smartMistakes.checked));
    if (plan) form.append('plan', JSON.stringify(plan));
    const job = await submitQueuedJob(form);
    const result = await waitForJob(job.id);
    setEditedResult(job.id, result);
  } catch (error) {
    progressBar.hidden = true;
    editStatus.textContent = error instanceof TypeError
      ? 'Editing engine unavailable. Check that the local app is running and try again.'
      : error.message;
    if (error instanceof TypeError) {
      engineAvailable = false;
      engineStatus.textContent = 'Editing engine unavailable. Start Editelle locally, then check the connection.';
      checkEngineButton.hidden = false;
    }
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
}

updateCaptionsButton.addEventListener('click', async () => {
  if (salesJobId && salesSelectedNumber && captionDirty && !processing) {
    await updateSalesCaptions();
    return;
  }
  if (!currentJobId || !captionDirty || processing) return;
  const texts = Array.from(captionWords.querySelectorAll('input'), (input) => input.value);
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  captionReviewStatus.textContent = 'Updating the preview and download…';
  try {
    const job = await responseJson(await fetch(`${engineUrl}/api/jobs/${currentJobId}/captions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ texts }),
    }));
    const result = await waitForJob(job.id);
    setEditedResult(job.id, result);
    captionReviewStatus.textContent = 'Captions updated in the preview and download.';
  } catch (error) {
    progressBar.hidden = true;
    captionReviewStatus.textContent = error instanceof TypeError
      ? 'Could not reach the local engine. Check that the local app is running and try again.'
      : error.message;
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
});

async function updateSalesCaptions() {
  const jobId = salesJobId;
  const number = salesSelectedNumber;
  const texts = Array.from(captionWords.querySelectorAll('input'), (input) => input.value);
  const pendingTimeline = timelineHasChanges() ? { index: timelineIndex, ...timelineDraft } : null;
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  captionReviewStatus.textContent = 'Updating the preview and download…';
  try {
    await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}/sales/${number}/captions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texts }),
    }));
    const result = await waitForJob(jobId);
    if (result.operation_error) throw new Error(result.operation_error);
    captionDirty = false;
    displaySalesResults(jobId, result, number);
    if (pendingTimeline) {
      selectTimelineSegment(pendingTimeline.index);
      timelineDraft = { start: pendingTimeline.start, end: pendingTimeline.end };
      updateTimelineVisual();
      timelineStatus.textContent = 'Captions updated. Select Update video to apply your timeline changes.';
    }
    captionReviewStatus.textContent = 'Captions updated in the preview and download.';
  } catch (error) {
    progressBar.hidden = true;
    captionReviewStatus.textContent = error instanceof TypeError ? 'Could not reach the local editing engine.' : error.message;
  } finally {
    processing = false;
    updateControls();
    renderClips();
  }
}

function preventUnappliedDownload(event) {
  if (processing || captionDirty || timelineHasChanges()) {
    event.preventDefault();
    if (captionDirty) captionReviewStatus.textContent = 'Update your captions before downloading.';
    if (timelineHasChanges()) timelineStatus.textContent = 'Update the video or reset the handles before downloading.';
  }
}
salesDownloadAll.addEventListener('click', preventUnappliedDownload);

showEditedButton.addEventListener('click', showEdited);
editModes.forEach((mode) => mode.addEventListener('change', () => {
  customInstructions.hidden = mode.value !== 'custom';
  clearPlan();
}));
editNotes.addEventListener('input', clearPlan);
smartMistakes.addEventListener('change', () => {
  invalidateResult('Smart mistake settings changed. Create a new video to update your edit.');
});
captionsEnabled.addEventListener('change', () => {
  invalidateResult('Caption settings changed. Create a new video to update your edit.');
  updateControls();
});
captionStyle.addEventListener('change', () => {
  invalidateResult('Caption settings changed. Create a new video to update your edit.');
});
downloadVideo.addEventListener('click', async (event) => {
  event.preventDefault();
  if (!editedUrl || downloading) return;
  if (captionDirty || processing) {
    captionReviewStatus.textContent = 'Update your captions before downloading.';
    return;
  }
  downloading = true;
  downloadVideo.setAttribute('aria-busy', 'true');
  editStatus.textContent = 'Preparing your download…';
  const videoUrl = editedUrl;
  try {
    const response = await fetch(`${videoUrl}&download=true`);
    if (!response.ok) throw new Error('Your video is no longer available. Please create it again.');
    const blob = await response.blob();
    if (editedUrl !== videoUrl || captionDirty || processing) throw new Error('Your edit changed. Update the video before downloading.');
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'editelle-video.mp4';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    editStatus.textContent = 'Your download is ready.';
  } catch (error) {
    editStatus.textContent = error instanceof TypeError
      ? 'Could not reach the local engine to download your video.'
      : error.message;
  } finally {
    downloading = false;
    downloadVideo.removeAttribute('aria-busy');
  }
});
checkEngineButton.addEventListener('click', checkEngine);
checkEngine();
