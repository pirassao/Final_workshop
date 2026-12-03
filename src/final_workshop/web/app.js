const connection = document.querySelector('#connection');
const messages = document.querySelector('#messages');
const chatForm = document.querySelector('#chat-form');
const messageInput = document.querySelector('#message');
const sendButton = document.querySelector('#send');
const fileInput = document.querySelector('#file');
const uploadForm = document.querySelector('#upload-form');
const uploadButton = document.querySelector('#upload');
const uploadResult = document.querySelector('#upload-result');
const selected = document.querySelector('#selected');
const dropzone = document.querySelector('#dropzone');
let selectedFile = null;

async function checkConnection() {
  try {
    const response = await fetch('/health', {cache: 'no-store'});
    const data = await response.json();
    if (!response.ok || data.status !== 'ok') throw new Error('API unavailable');
    connection.className = 'connection online';
    connection.querySelector('span').textContent = 'API connected';
    connection.title = 'The FastAPI server is responding. Other services are checked when used.';
  } catch {
    connection.className = 'connection offline';
    connection.querySelector('span').textContent = 'API unreachable';
    connection.title = 'Unable to reach the FastAPI server.';
  }
}
checkConnection();
setInterval(checkConnection, 15000);

function addMessage(text, role, citations = []) {
  const row = document.createElement('div');
  row.className = `message ${role}`;
  if (role !== 'user') {
    const avatar = document.createElement('div');
    avatar.className = 'avatar'; avatar.setAttribute('aria-hidden', 'true'); avatar.textContent = '✳';
    row.append(avatar);
  }
  const content = document.createElement('div'); content.className = 'message-content';
  const name = document.createElement('span'); name.className = 'message-name';
  name.textContent = role === 'user' ? 'YOU' : 'ASSISTANT';
  const bubble = document.createElement('div'); bubble.className = 'bubble'; bubble.textContent = text;
  content.append(name, bubble);
  if (citations.length) {
    const refs = document.createElement('p'); refs.className = 'citations';
    refs.textContent = 'Sources: ' + citations.map(c => `${c.document_name || 'Document'}, page ${c.page}`).join(' · ');
    content.append(refs);
    citations.filter(c => c.usage_status === 'review_required').forEach(c => {
      const base = `/documents/${encodeURIComponent(c.document_id)}/pages/${encodeURIComponent(c.page)}/preview`;
      const box = document.createElement('div'); box.className = 'citations';
      const label = document.createElement('p'); label.textContent = 'Needs review — check the original page.';
      const link = document.createElement('a'); link.href = base; link.target = '_blank'; link.rel = 'noopener';
      link.textContent = `Open full page ${c.page}`;
      const preview = document.createElement('img'); preview.alt = `Preview of page ${c.page} requiring review`;
      preview.src = c.region_id ? `${base}?region_id=${encodeURIComponent(c.region_id)}` : c.table_id ? `${base}?table_id=${encodeURIComponent(c.table_id)}` : base;
      preview.style.maxWidth = '100%'; preview.loading = 'lazy';
      box.append(label, link, document.createElement('br'), preview); content.append(box);
    });
  }
  row.append(content); messages.append(row); messages.scrollTop = messages.scrollHeight;
}

chatForm.addEventListener('submit', async event => {
  event.preventDefault();
  const text = messageInput.value.trim();
  if (!text || sendButton.disabled) return;
  addMessage(text, 'user'); messageInput.value = ''; sendButton.disabled = true;
  try {
    const response = await fetch('/chat', {method: 'POST', headers: {'Content-Type': 'application/json'},
      credentials: 'same-origin', body: JSON.stringify({message: text})});
    if (!response.ok) throw new Error(`Server error (${response.status}).`);
    const data = await response.json();
    if (typeof data.reply !== 'string') throw new Error('Invalid server response.');
    addMessage(data.reply, 'assistant', Array.isArray(data.citations) ? data.citations : []);
  } catch (error) {
    addMessage(`Could not get a response. ${error.message}`, 'error');
    checkConnection();
  } finally { sendButton.disabled = false; messageInput.focus(); }
});
document.querySelectorAll('[data-prompt]').forEach(button => button.addEventListener('click', () => {
  messageInput.value = button.dataset.prompt; messageInput.focus();
}));
messageInput.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); chatForm.requestSubmit(); }
});

function selectFile(file) {
  selectedFile = file || null; uploadResult.textContent = ''; uploadResult.className = 'upload-result';
  if (selectedFile && !selectedFile.name.toLowerCase().endsWith('.pdf')) {
    selectedFile = null; uploadResult.className = 'upload-result error'; uploadResult.textContent = 'Select a PDF file.';
  }
  selected.hidden = !selectedFile;
  selected.textContent = selectedFile ? `Selected document: ${selectedFile.name}` : '';
  uploadButton.disabled = !selectedFile;
}
fileInput.addEventListener('change', () => selectFile(fileInput.files[0]));
['dragenter', 'dragover'].forEach(type => dropzone.addEventListener(type, event => {event.preventDefault(); dropzone.classList.add('dragover');}));
['dragleave', 'drop'].forEach(type => dropzone.addEventListener(type, event => {event.preventDefault(); dropzone.classList.remove('dragover');}));
dropzone.addEventListener('drop', event => selectFile(event.dataTransfer.files[0]));
uploadForm.addEventListener('submit', async event => {
  event.preventDefault(); if (!selectedFile) return;
  uploadButton.disabled = true; uploadButton.textContent = 'Processing…';
  uploadResult.className = 'upload-result'; uploadResult.textContent = 'Uploading and indexing. This may take a few minutes.';
  const data = new FormData(); data.append('file', selectedFile);
  try {
    const response = await fetch('/documents', {method: 'POST', body: data, credentials: 'same-origin'});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : `Server error (${response.status}).`);
    if (result.index_status === 'indexed') {
      uploadResult.textContent = result.duplicate
        ? `This file is already in your documents, even if its name is different. You don't need to upload it again. You can ask about it in the chat.`
        : `Document indexed: ${result.original_filename || selectedFile.name}. You can now ask about it in the chat.`;
      if (result.status === 'needs_review') uploadResult.textContent += ' The document contains content that needs review; check the original source for uncertain passages.';
      selectedFile = null; fileInput.value = ''; selected.hidden = true;
    } else {
      uploadResult.className = 'upload-result error';
      uploadResult.textContent = `Document is not ready for search. Processing status: ${result.status || 'unknown'}; index: ${result.index_status || 'unknown'}.`;
      if (result.duplicate) uploadResult.textContent = `This file is already in your documents; you don't need to upload it again. ${uploadResult.textContent}`;
    }
    await loadDocuments();
    if (result.status === 'completed' || result.status === 'needs_review') await openReviews(result.document_id);
  } catch (error) {
    uploadResult.className = 'upload-result error'; uploadResult.textContent = `Upload failed. ${error.message}`; checkConnection();
  } finally { uploadButton.disabled = !selectedFile; uploadButton.innerHTML = 'Upload document <span>＋</span>'; }
});

const reviewDialog = document.querySelector('#review-dialog');
const reviewContent = document.querySelector('#review-content');
const reviewError = document.querySelector('#review-error');
let reviewDocument = null;

async function loadDocuments() {
  const list = document.querySelector('#document-list');
  try {
    const response = await fetch('/documents', {cache: 'no-store'});
    if (!response.ok) throw new Error('Unable to load documents.');
    const data = await response.json();
    list.replaceChildren();
    if (!data.documents.length) { list.textContent = 'No documents uploaded yet.'; return; }
    data.documents.forEach(doc => {
      const item = document.createElement('div'); item.className = 'document-item';
      const label = document.createElement('div');
      const title = document.createElement('strong'); title.textContent = doc.original_filename || 'Document';
      const state = document.createElement('div'); state.textContent = `${doc.page_count} pages · ${doc.index_status || 'unknown'}`;
      label.append(title, state); item.append(label);
      if (doc.index_status !== 'not_indexed') {
        const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remove from index';
        remove.addEventListener('click', async () => {
          if (!window.confirm(`Remove “${doc.original_filename}” from the search index? The uploaded PDF and extraction results will be kept.`)) return;
          remove.disabled = true;
          try {
            const result = await fetch(`/documents/${encodeURIComponent(doc.document_id)}/index`, {method: 'DELETE'});
            const body = await result.json();
            if (!result.ok) throw new Error(body.detail || 'Unable to remove document.');
            uploadResult.className = 'upload-result'; uploadResult.textContent = 'Removed from search index. The uploaded PDF remains available for re-indexing.';
          } catch (error) { uploadResult.className = 'upload-result error'; uploadResult.textContent = error.message; }
          await loadDocuments();
        });
        item.append(remove);
      }
      list.append(item);
    });
  } catch (error) { list.textContent = error.message; }
}
loadDocuments();
document.querySelector('#review-close').addEventListener('click', () => reviewDialog.close());

async function openReviews(documentId, showAll = false) {
  reviewDocument = documentId; reviewError.textContent = '';
  try {
    const response = await fetch(`/documents/${encodeURIComponent(documentId)}/regions`);
    if (!response.ok) throw new Error('Unable to load unreadable areas.');
    const data = await response.json();
    if (!data.regions.length) { document.querySelector('#review-open').hidden = true; return; }
    document.querySelector('#review-summary').textContent =
      `${data.regions.length} unreadable ${data.regions.length === 1 ? 'area was' : 'areas were'} found in this document. The document may be incomplete for search. Check each area and choose whether it is needed.`;
    const reopen = document.querySelector('#review-open'); reopen.hidden = false;
    reopen.onclick = () => openReviews(documentId, true);
    if (!showAll && data.regions.every(r => r.review)) return;
    const region = (showAll ? data.regions[0] : data.regions.find(r => !r.review)) || data.regions[0];
    showRegion(data.regions, region);
    if (!reviewDialog.open) reviewDialog.showModal();
  } catch (error) { uploadResult.textContent += ` ${error.message}`; }
}

function showRegion(regions, region) {
  reviewContent.replaceChildren(); reviewError.textContent = '';
  const heading = document.createElement('h3');
  heading.textContent = `Page ${region.page} — area ${regions.indexOf(region) + 1} of ${regions.length}`;
  const navigation = document.createElement('div');
  regions.forEach((item, index) => {
    const button = document.createElement('button'); button.type = 'button';
    button.textContent = `${index + 1}: ${item.review ? 'reviewed' : 'pending'}`;
    button.addEventListener('click', () => showRegion(regions, item)); navigation.append(button);
  });
  const base = `/documents/${encodeURIComponent(reviewDocument)}/pages/${region.page}/preview`;
  const regionUrl = `${base}?region_id=${encodeURIComponent(region.region_id)}`;
  const contextLabel = document.createElement('p'); contextLabel.textContent = 'Page overview — the area to check is outlined in red.';
  const image = document.createElement('img'); image.src = `${regionUrl}&highlight=true`;
  image.alt = `Page ${region.page}, with the area to review outlined in red`;
  const link = document.createElement('a'); link.href = `${regionUrl}&highlight=true`; link.target = '_blank'; link.rel = 'noopener'; link.textContent = 'Open highlighted page at full size';
  const detailLabel = document.createElement('p'); detailLabel.textContent = 'Area detail:';
  const detail = document.createElement('img'); detail.src = regionUrl;
  detail.alt = `Detail of the area to review on page ${region.page}`;
  const question = document.createElement('p'); question.textContent = 'Is this area needed?';
  const no = document.createElement('button'); no.type = 'button'; no.textContent = 'Not needed';
  const yes = document.createElement('button'); yes.type = 'button'; yes.textContent = 'Needed';
  const form = document.createElement('form'); form.hidden = region.review?.decision !== 'needed';
  const fields = {};
  [['description', 'What does this area contain?', 4000], ['transcription', 'Readable text or data', 12000], ['notes', 'Notes or doubts (optional)', 4000]].forEach(([key, title, max]) => {
    const label = document.createElement('label'); label.textContent = title;
    const field = document.createElement('textarea'); field.maxLength = max; field.value = region.review?.[key] || '';
    fields[key] = field; label.append(field); form.append(label);
  });
  const hint = document.createElement('p'); hint.textContent = 'Provide a description or transcription. A description alone does not establish the missing data.';
  const save = document.createElement('button'); save.type = 'submit'; save.textContent = 'Save and update search'; form.append(hint, save);
  yes.addEventListener('click', () => { form.hidden = false; fields.description.focus(); });
  async function submit(decision) {
    reviewError.textContent = ''; no.disabled = yes.disabled = save.disabled = true;
    try {
      const body = {decision};
      if (decision === 'needed') {
        for (const [key, field] of Object.entries(fields)) body[key] = field.value;
        if (!body.description.trim() && !body.transcription.trim()) throw new Error('Provide a description or transcription.');
      }
      const response = await fetch(`/documents/${encodeURIComponent(reviewDocument)}/regions/${encodeURIComponent(region.region_id)}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'Unable to save.');
      region.review = body;
      const next = regions.find(r => !r.review);
      if (next) showRegion(regions, next);
      else { reviewDialog.close(); uploadResult.textContent = data.index_status === 'indexed'
        ? 'Area decisions saved and search updated.' : 'Area decisions saved. No searchable content is available yet.'; }
    } catch (error) { reviewError.textContent = error.message; }
    finally { no.disabled = yes.disabled = save.disabled = false; }
  }
  no.addEventListener('click', () => submit('not_needed'));
  form.addEventListener('submit', event => { event.preventDefault(); submit('needed'); });
  reviewContent.append(heading, navigation, contextLabel, image, link, detailLabel, detail, question, no, yes, form);
}
