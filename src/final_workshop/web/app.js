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
    refs.textContent = 'Sources: ' + citations.map(c => `${c.document_id}, page ${c.page}`).join(' · ');
    content.append(refs);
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
      uploadResult.textContent = `${result.duplicate ? 'Document already exists' : 'Document indexed'}: ${result.document_id}. You can now ask about it in the chat.`;
      if (result.status === 'needs_review') uploadResult.textContent += ' The document contains content that needs review; some passages may be excluded from search.';
      selectedFile = null; fileInput.value = ''; selected.hidden = true;
    } else {
      uploadResult.className = 'upload-result error';
      uploadResult.textContent = `Document is not ready for search. Processing status: ${result.status || 'unknown'}; index: ${result.index_status || 'unknown'}.`;
    }
  } catch (error) {
    uploadResult.className = 'upload-result error'; uploadResult.textContent = `Upload failed. ${error.message}`; checkConnection();
  } finally { uploadButton.disabled = !selectedFile; uploadButton.innerHTML = 'Upload document <span>＋</span>'; }
});
