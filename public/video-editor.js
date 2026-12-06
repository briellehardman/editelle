const fileInput = document.querySelector('#video-files');
const dropZone = document.querySelector('#drop-zone');
const clipList = document.querySelector('#clip-list');
const clipCount = document.querySelector('#clip-count');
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
const engineUrl = 'http://127.0.0.1:8000';

const clips = [];
let selectedClip = null;
let importing = false;
let processing = false;
let engineAvailable = false;
let editedUrl = null;
let showingEdited = false;
let downloading = false;

function updateControls() {
  fileInput.disabled = importing || processing;
  createButton.disabled = !engineAvailable || !clips.length || importing || processing;
}

function invalidateResult() {
  if (!editedUrl) return;
  editedUrl = null;
  resultPanel.hidden = true;
  progressBar.hidden = true;
  editStatus.textContent = 'Clips changed. Create a new video to update your edit.';
  if (showingEdited) selectClip(clips[0] || null);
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

function readClip(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement('video');
    let finished = false;
    const timer = setTimeout(() => finish('This video took too long to open.'), 30000);

    function finish(error) {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      video.removeAttribute('src');
      video.load();
      if (error) {
        URL.revokeObjectURL(url);
        reject(new Error(error));
      }
    }

    video.addEventListener('error', () => finish('This video could not be opened. Its format or codec may not be supported by your browser.'));
    video.addEventListener('loadeddata', () => {
      if (!Number.isFinite(video.duration) || !video.videoWidth || !video.videoHeight) {
        finish('This file does not contain a supported video.');
        return;
      }

      const width = video.videoWidth;
      const height = video.videoHeight;
      const canvas = document.createElement('canvas');
      const scale = Math.min(1, 240 / Math.max(width, height));
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      try {
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        const clip = { file, url, width, height, duration: video.duration, thumbnail: canvas.toDataURL('image/jpeg', 0.8) };
        finish();
        resolve(clip);
      } catch {
        finish('A preview thumbnail could not be created for this video.');
      }
    });
    video.preload = 'auto';
    video.muted = true;
    video.src = url;
    video.load();
  });
}

function selectClip(clip) {
  selectedClip = clip;
  showingEdited = false;
  previewError.textContent = '';
  if (clip) {
    preview.src = clip.url;
    preview.hidden = false;
    previewEmpty.hidden = true;
    previewInfo.textContent = `${clip.file.name} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`;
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
    image.src = clip.thumbnail;
    image.alt = '';
    const details = document.createElement('span');
    details.className = 'clip-details';
    const name = document.createElement('strong');
    name.textContent = clip.file.name;
    const meta = document.createElement('span');
    meta.textContent = `${formatDuration(clip.duration)} · ${clip.width} × ${clip.height} · ${orientation(clip.width, clip.height)}`;
    details.append(name, meta);
    select.append(image, details);
    select.addEventListener('click', () => {
      if (selectedClip !== clip) selectClip(clip);
      renderClips(clip);
    });

    const actions = document.createElement('div');
    actions.className = 'clip-actions';
    actions.append(
      makeAction(`Move ${clip.file.name} earlier`, '↑', processing || index === 0, () => {
        [clips[index - 1], clips[index]] = [clips[index], clips[index - 1]];
        invalidateResult();
        renderClips(clip, 0);
      }),
      makeAction(`Move ${clip.file.name} later`, '↓', processing || index === clips.length - 1, () => {
        [clips[index + 1], clips[index]] = [clips[index], clips[index + 1]];
        invalidateResult();
        renderClips(clip, 1);
      }),
      makeAction(`Remove ${clip.file.name}`, '×', processing, () => {
        clips.splice(index, 1);
        invalidateResult();
        if (selectedClip === clip) selectClip(clips[Math.min(index, clips.length - 1)] || null);
        URL.revokeObjectURL(clip.url);
        const nextClip = clips[Math.min(index, clips.length - 1)];
        renderClips(nextClip);
        updateControls();
        if (!nextClip) fileInput.focus();
      })
    );
    item.append(select, actions);
    clipList.append(item);
  });

  if (focusClip) {
    const item = clipList.children[clips.indexOf(focusClip)];
    const action = item.querySelectorAll('.clip-action')[focusAction];
    (action && !action.disabled ? action : item.querySelector('.clip-select')).focus();
  }
}

async function addFiles(files) {
  if (!files.length) return;
  if (processing) {
    uploadStatus.textContent = 'Please wait until your video has finished processing.';
    return;
  }
  if (importing) {
    uploadStatus.textContent = 'Please wait until your current clips have finished loading.';
    return;
  }
  importing = true;
  updateControls();
  const errors = [];
  let added = 0;

  for (const file of files) {
    uploadStatus.textContent = `Loading ${file.name}…`;
    if (!/\.(mp4|mov)$/i.test(file.name)) {
      errors.push(`${file.name}: Please choose an MP4 or MOV file.`);
      continue;
    }
    try {
      const clip = await readClip(file);
      invalidateResult();
      clips.push(clip);
      if (!selectedClip) selectClip(clip);
      added += 1;
      renderClips();
    } catch (error) {
      errors.push(`${file.name}: ${error.message}`);
    }
  }

  importing = false;
  updateControls();
  uploadStatus.textContent = [added ? `${added} ${added === 1 ? 'clip' : 'clips'} added.` : '', ...errors].filter(Boolean).join(' ');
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
preview.addEventListener('error', () => {
  if ((selectedClip || showingEdited) && preview.getAttribute('src')) {
    previewError.textContent = 'This clip could not be played in your browser.';
  }
});

async function checkEngine() {
  engineStatus.textContent = 'Checking the local editing engine…';
  checkEngineButton.hidden = true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3000);
  try {
    const response = await fetch(`${engineUrl}/api/health`, { signal: controller.signal });
    if (!response.ok) throw new Error('The local editing engine is not ready.');
    engineAvailable = true;
    engineStatus.textContent = 'Local editing engine connected.';
  } catch {
    engineAvailable = false;
    engineStatus.textContent = 'Editing engine unavailable. Start Editelle locally, then check the connection.';
    checkEngineButton.hidden = false;
  } finally {
    clearTimeout(timer);
    updateControls();
  }
}

async function responseJson(response) {
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || 'The editing engine could not complete the request.');
  return data;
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

createButton.addEventListener('click', async () => {
  if (clips.length > 20) {
    editStatus.textContent = 'Please choose 20 clips or fewer for each video.';
    return;
  }
  processing = true;
  updateControls();
  renderClips();
  resultPanel.hidden = true;
  editedUrl = null;
  if (showingEdited) selectClip(clips[0] || null);
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  editStatus.textContent = 'Sending clips to the local engine…';
  try {
    const form = new FormData();
    clips.forEach((clip) => form.append('files', clip.file));
    const job = await responseJson(await fetch(`${engineUrl}/api/jobs`, { method: 'POST', body: form }));
    let result;
    do {
      result = await responseJson(await fetch(`${engineUrl}/api/jobs/${job.id}`));
      progressBar.value = result.progress;
      editStatus.textContent = `${result.stage} · ${Math.round(result.progress)}%`;
      if (result.status === 'failed') throw new Error(result.error);
      if (result.status !== 'complete') await new Promise((resolve) => setTimeout(resolve, 750));
    } while (result.status !== 'complete');
    editedUrl = `${engineUrl}/api/jobs/${job.id}/video`;
    durationSummary.textContent = `Original: ${formatExactDuration(result.original_duration)}  ·  Edited: ${formatExactDuration(result.edited_duration)}`;
    resultWarnings.textContent = result.warnings.join(' ');
    downloadVideo.href = `${editedUrl}?download=true`;
    resultPanel.hidden = false;
    showEdited();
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
});

showEditedButton.addEventListener('click', showEdited);
downloadVideo.addEventListener('click', async (event) => {
  event.preventDefault();
  if (!editedUrl || downloading) return;
  downloading = true;
  downloadVideo.setAttribute('aria-busy', 'true');
  editStatus.textContent = 'Preparing your download…';
  const videoUrl = editedUrl;
  try {
    const response = await fetch(`${videoUrl}?download=true`);
    if (!response.ok) throw new Error('Your video is no longer available. Please create it again.');
    const blob = await response.blob();
    if (editedUrl !== videoUrl) throw new Error('Clips changed. Create a new video before downloading.');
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
