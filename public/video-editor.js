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
const engineUrl = 'http://127.0.0.1:8000';
const maxClips = 20;
const isSales = new URLSearchParams(location.search).get('studio') === 'sales';
const salesOptions = document.querySelector('#sales-options');
const salesPlatform = document.querySelector('#sales-platform');
const salesCount = document.querySelector('#sales-count');
const salesDurations = document.querySelector('#sales-durations');
const salesResults = document.querySelector('#sales-results');
const salesVideoList = document.querySelector('#sales-video-list');
const salesWarnings = document.querySelector('#sales-warnings');
const salesDownloadAll = document.querySelector('#sales-download-all');
const salesBasicEdit = document.querySelector('#sales-basic-edit');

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
  document.querySelector('#automatic-hint').textContent = 'Sales batches require Ollama and local speech and vision models. Basic single-video editing is available if AI is unavailable.';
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
let editedUrl = null;
let showingEdited = false;
let downloading = false;
let currentJobId = null;
let captionDirty = false;
let pendingPlan = null;
let salesJobId = null;
let salesSelectedNumber = null;

function updateControls() {
  fileInput.disabled = importing || processing;
  captionsEnabled.disabled = processing;
  smartMistakes.disabled = processing;
  editModes.forEach((mode) => { mode.disabled = processing; });
  editNotes.disabled = processing;
  confirmPlan.disabled = processing;
  captionStyle.disabled = processing || !captionsEnabled.checked;
  createButton.disabled = !engineAvailable || (isSales && !salesAvailable) || !clips.length || importing || processing;
  updateCaptionsButton.disabled = processing || !captionDirty;
  captionWords.querySelectorAll('input').forEach((input) => { input.disabled = processing; });
  downloadVideo.setAttribute('aria-disabled', String(processing || captionDirty));
  salesOptions.querySelectorAll('select, input').forEach((input) => { input.disabled = processing; });
  salesVideoList.querySelectorAll('button, textarea').forEach((input) => { input.disabled = processing; });
  salesBasicEdit.disabled = processing || importing || !engineAvailable || !clips.length;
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
  totalDuration.textContent = `Total footage: ${formatDuration(clips.reduce((total, clip) => total + clip.duration, 0))}`;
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
  if (files.length > maxClips - clips.length) {
    uploadStatus.textContent = `A project can contain at most ${maxClips} clips. Remove clips or choose fewer files; none were added.`;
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
    const health = await response.json();
    engineAvailable = true;
    salesAvailable = health.sales_batches === true;
    if (isSales && !salesAvailable) {
      engineStatus.textContent = 'Restart Editelle to enable Sales batches. Basic single-video editing is still available.';
      salesBasicEdit.hidden = false;
      checkEngineButton.hidden = false;
    } else {
      engineStatus.textContent = 'Local editing engine connected.';
      salesBasicEdit.hidden = true;
    }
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
    result = await responseJson(await fetch(`${engineUrl}/api/jobs/${jobId}`));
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

function showSalesVideo(jobId, video) {
  if (captionDirty) {
    captionReviewStatus.textContent = 'Update your caption changes before switching videos.';
    return;
  }
  salesSelectedNumber = video.number;
  selectedClip = null;
  showingEdited = true;
  previewError.textContent = '';
  preview.src = `${engineUrl}/api/jobs/${jobId}/sales/${video.number}/video?v=${video.version}`;
  preview.hidden = false;
  previewEmpty.hidden = true;
  previewInfo.textContent = `Video ${video.number} · ${formatExactDuration(video.duration)}`;
  renderCaptionWords(video.words);
  renderClips();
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
    approach.textContent = `AI approach to review: ${video.approach}`;
    const warning = document.createElement('p');
    warning.className = 'notes-hint';
    warning.textContent = video.warnings.join(' ');
    const previewButton = document.createElement('button');
    previewButton.type = 'button';
    previewButton.className = 'editor-secondary';
    previewButton.textContent = 'Preview';
    previewButton.addEventListener('click', () => showSalesVideo(jobId, video));
    const download = document.createElement('a');
    download.className = 'editor-secondary';
    download.textContent = 'Download MP4 ↓';
    download.href = `${engineUrl}/api/jobs/${jobId}/sales/${video.number}/video?download=true&v=${video.version}`;
    download.download = `editelle-sales-${video.number}.mp4`;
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
    actions.append(previewButton, download, regenerate, undo);
    card.append(title, approach, warning, actions, revision, revise);
    salesVideoList.append(card);
  });
  salesDownloadAll.href = `${engineUrl}/api/jobs/${jobId}/sales/download`;
  salesResults.hidden = false;
  showSalesVideo(jobId, result.videos.find((video) => video.number === selectedNumber) || result.videos[0]);
}

async function createSalesBatch(instructions) {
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
  processing = true;
  updateControls();
  renderClips();
  progressBar.hidden = false;
  progressBar.removeAttribute('value');
  editStatus.textContent = 'Sending clips to the local engine…';
  salesBasicEdit.hidden = true;
  try {
    const form = new FormData();
    clips.forEach((clip) => form.append('files', clip.file));
    form.append('studio', 'sales');
    form.append('platform', salesPlatform.value);
    form.append('durations', JSON.stringify(durations));
    form.append('instructions', instructions);
    form.append('captions', String(captionsEnabled.checked));
    form.append('caption_style', captionStyle.value);
    form.append('smart_mistakes', String(smartMistakes.checked));
    const job = await responseJson(await fetch(`${engineUrl}/api/jobs`, { method: 'POST', body: form }));
    const result = await waitForJob(job.id);
    displaySalesResults(job.id, result);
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
  salesBasicEdit.addEventListener('click', () => {
    salesResults.hidden = true;
    salesJobId = null;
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
    clips.forEach((clip) => form.append('files', clip.file));
    form.append('captions', String(captionsEnabled.checked));
    form.append('caption_style', captionStyle.value);
    form.append('smart_mistakes', String(smartMistakes.checked));
    if (plan) form.append('plan', JSON.stringify(plan));
    const job = await responseJson(await fetch(`${engineUrl}/api/jobs`, { method: 'POST', body: form }));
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
