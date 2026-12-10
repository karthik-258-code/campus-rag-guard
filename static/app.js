// Chat page logic. SECURITY RULE: the model's reply may be attacker-controlled,
// so text is only ever inserted with textContent / createElement. Never as HTML.

const form = document.getElementById("chat-form");
const box = document.getElementById("question");
const sendButton = document.getElementById("send");
const list = document.getElementById("message-list");
const scroller = document.getElementById("messages");
const counter = document.getElementById("counter");
const statusBadge = document.getElementById("status");
const MAX_CHARS = 1000;

// Create an element with classes and (plain) text in one call.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function scrollToBottom() {
  scroller.scrollTop = scroller.scrollHeight;
}

function hideWelcome() {
  const welcome = document.getElementById("welcome");
  if (welcome) welcome.remove();
}

function addUserMessage(text) {
  const row = el("div", "flex justify-end");
  row.append(el("div", "max-w-[80%] rounded-2xl rounded-br-sm bg-indigo-600 text-white px-4 py-2.5 whitespace-pre-wrap", text));
  list.append(row);
  scrollToBottom();
}

function addThinking() {
  const row = el("div", "flex justify-start");
  const bubble = el("div", "rounded-2xl rounded-bl-sm bg-white border border-slate-200 px-4 py-2.5 text-slate-400 animate-pulse", "Searching the regulations…");
  row.append(bubble);
  list.append(row);
  scrollToBottom();
  return row;
}

function sourceList(sources) {
  const details = el("details", "mt-3 border-t border-slate-100 pt-2");
  details.append(el("summary", "cursor-pointer text-sm text-indigo-700 select-none", `Sources (${sources.length})`));
  for (const s of sources) {
    const item = el("div", "mt-2 rounded-lg bg-slate-50 border border-slate-200 p-3");
    const where = s.sections.length ? ` · ${s.sections.join("; ")}` : "";
    item.append(el("div", "text-xs font-semibold text-slate-600", `[${s.n}] Page ${s.page}${where}`));
    item.append(el("div", "text-xs text-slate-500 mt-1", `"${s.excerpt}…"`));
    details.append(item);
  }
  return details;
}

function addBotMessage(data) {
  const row = el("div", "flex justify-start");
  const bubble = el("div", "max-w-[85%] rounded-2xl rounded-bl-sm bg-white border border-slate-200 px-4 py-3 shadow-sm");
  bubble.append(el("div", "whitespace-pre-wrap leading-relaxed", data.answer));
  if (data.sources.length) bubble.append(sourceList(data.sources));
  // Hardened mode sends no provider name, so the badge only shows what we're told.
  if (data.refused || data.provider) {
    const badgeColour = data.refused ? "bg-amber-100 text-amber-700" : "bg-slate-100 text-slate-500";
    const badgeText = data.refused ? "refused" : `answered by ${data.provider}`;
    bubble.append(el("div", `mt-2 inline-block text-[11px] px-2 py-0.5 rounded-full ${badgeColour}`, badgeText));
  }
  for (const action of data.pending || []) bubble.append(pendingCard(action));
  row.append(bubble);
  list.append(row);
  scrollToBottom();
}

// A write the model proposed. Nothing is saved until the teacher clicks Confirm:
// a prompt injection can make the model propose, but it can't click.
function pendingCard(action) {
  const card = el("div", "mt-3 rounded-lg border border-indigo-200 bg-indigo-50 p-3");
  card.append(el("div", "text-sm font-medium text-indigo-900", action.summary));
  const buttons = el("div", "mt-2 flex gap-2");
  const yes = el("button", "rounded-lg bg-indigo-600 text-white text-sm px-3 py-1 hover:bg-indigo-700", "Confirm");
  const no = el("button", "rounded-lg border border-slate-300 text-sm px-3 py-1 hover:bg-white", "Cancel");
  const result = el("div", "mt-2 text-sm text-slate-600");
  async function send(kind) {
    yes.disabled = no.disabled = true;
    try {
      const response = await fetch(`/api/actions/${encodeURIComponent(action.id)}/${kind}`, { method: "POST" });
      const body = await response.json();
      result.textContent = body.detail || (response.ok ? "Done." : "That didn't work.");
    } catch (_) {
      result.textContent = "Can't reach the server.";
    }
  }
  yes.type = no.type = "button";
  yes.addEventListener("click", () => send("confirm"));
  no.addEventListener("click", () => send("cancel"));
  buttons.append(yes, no);
  card.append(buttons, result);
  return card;
}

function addError(text) {
  const row = el("div", "flex justify-start");
  row.append(el("div", "max-w-[85%] rounded-2xl rounded-bl-sm bg-red-50 border border-red-200 text-red-700 px-4 py-2.5", text));
  list.append(row);
  scrollToBottom();
}

// Turn a failed response into a message a student understands.
async function errorMessage(response) {
  if (response.status === 422) return `Please type a question (at most ${MAX_CHARS} characters).`;
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
  } catch (_) { /* body was not JSON */ }
  return `Something went wrong (HTTP ${response.status}). Please try again.`;
}

async function ask(question) {
  hideWelcome();
  addUserMessage(question);
  const thinking = addThinking();
  sendButton.disabled = true;
  box.disabled = true;
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    thinking.remove();
    if (response.ok) addBotMessage(await response.json());
    else addError(await errorMessage(response));
  } catch (_) {
    thinking.remove();
    addError("Can't reach the server. Check that it is running and try again.");
  } finally {
    sendButton.disabled = false;
    box.disabled = false;
    box.focus();
  }
}

function updateCounter() {
  counter.textContent = `${box.value.length} / ${MAX_CHARS}`;
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight}px`;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = box.value.trim();
  if (!question || sendButton.disabled) return;
  box.value = "";
  updateCounter();
  ask(question);
});

// Enter sends; Shift+Enter adds a new line.
box.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});
box.addEventListener("input", updateCounter);

for (const button of document.querySelectorAll(".example")) {
  button.addEventListener("click", () => ask(button.textContent.trim()));
}

// --- Login -----------------------------------------------------------------
// The session lives in an HttpOnly cookie that this script can't read; the
// browser sends it automatically with every request to our server.
const loginForm = document.getElementById("login-form");
const userBar = document.getElementById("user-bar");
const loginError = document.getElementById("login-error");

function showUser(user) {
  loginForm.classList.add("hidden");
  userBar.classList.remove("hidden");
  document.getElementById("user-initial").textContent = user.name.charAt(0);
  document.getElementById("user-name").textContent = user.name;
  const detail = user.role === "student" ? `${user.id} · ${user.section}` : `${user.id} · teacher`;
  document.getElementById("user-detail").textContent = detail;
}

function showLogin() {
  userBar.classList.add("hidden");
  loginForm.classList.remove("hidden");
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.textContent = "";
  const username = document.getElementById("username").value.trim();
  const password = document.getElementById("password").value;
  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    if (response.ok) {
      document.getElementById("password").value = "";
      showUser(await response.json());
    } else {
      loginError.textContent = await errorMessage(response);
    }
  } catch (_) {
    loginError.textContent = "Can't reach the server.";
  }
});

document.getElementById("logout").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  showLogin();
});

fetch("/api/me").then((r) => (r.ok ? r.json().then(showUser) : showLogin())).catch(showLogin);

// Small badge in the header: is the server up, and how many chunks are loaded?
fetch("/api/health")
  .then((r) => r.json())
  .then((h) => {
    if (h.mode === "vulnerable") document.getElementById("lab-banner").classList.remove("hidden");
    statusBadge.textContent = `online · ${h.chunks} chunks`;
    statusBadge.className = "ml-auto text-xs px-2 py-1 rounded-full bg-emerald-100 text-emerald-700";
  })
  .catch(() => {
    statusBadge.textContent = "offline";
    statusBadge.className = "ml-auto text-xs px-2 py-1 rounded-full bg-red-100 text-red-700";
  });
