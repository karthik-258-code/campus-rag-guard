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

// Shared looks, so light and dark mode stay consistent.
const BOT_BUBBLE =
  "max-w-[85%] rounded-2xl rounded-tl-md border border-neutral-200 bg-white px-4 py-3 shadow-sm " +
  "dark:border-white/10 dark:bg-neutral-900 dark:shadow-black/30";

function avatar() {
  return el("div",
    "h-8 w-8 shrink-0 rounded-lg bg-linear-to-br from-orange-500 to-amber-400 grid place-items-center " +
    "text-[10px] font-black text-neutral-950 shadow-md shadow-orange-500/30", "R22");
}

function botRow() {
  const row = el("div", "flex justify-start gap-3");
  row.append(avatar());
  return row;
}

function addUserMessage(text) {
  const row = el("div", "flex justify-end");
  row.append(el("div",
    "max-w-[80%] rounded-2xl rounded-tr-md bg-linear-to-br from-orange-500 to-amber-500 text-neutral-950 " +
    "font-medium px-4 py-2.5 shadow-lg shadow-orange-500/20 whitespace-pre-wrap", text));
  list.append(row);
  scrollToBottom();
}

function addThinking() {
  const row = botRow();
  const bubble = el("div", `${BOT_BUBBLE} flex items-center gap-1.5 text-neutral-400`);
  for (const delay of ["0ms", "150ms", "300ms"]) {
    const dot = el("span", "h-2 w-2 rounded-full bg-orange-500 animate-bounce");
    dot.style.animationDelay = delay;
    bubble.append(dot);
  }
  bubble.append(el("span", "ml-2 text-sm", "Searching the regulations"));
  row.append(bubble);
  list.append(row);
  scrollToBottom();
  return row;
}

function sourceList(sources) {
  const details = el("details", "mt-3 border-t border-neutral-200 dark:border-white/10 pt-2");
  details.append(el("summary",
    "cursor-pointer select-none text-sm font-medium text-orange-600 hover:text-orange-500 dark:text-orange-400",
    `Sources (${sources.length})`));
  for (const s of sources) {
    const item = el("div", "mt-2 rounded-xl border border-neutral-200 bg-neutral-50 p-3 dark:border-white/10 dark:bg-neutral-950");
    const where = s.sections.length ? ` · ${s.sections.join("; ")}` : "";
    item.append(el("div", "text-xs font-semibold text-neutral-700 dark:text-neutral-300", `[${s.n}] Page ${s.page}${where}`));
    item.append(el("div", "mt-1 text-xs leading-relaxed text-neutral-500 dark:text-neutral-400", `"${s.excerpt}…"`));
    details.append(item);
  }
  return details;
}

function addBotMessage(data) {
  const row = botRow();
  const bubble = el("div", BOT_BUBBLE);
  bubble.append(el("div", "whitespace-pre-wrap leading-relaxed", data.answer));
  if (data.sources.length) bubble.append(sourceList(data.sources));
  // Hardened mode sends no provider name, so the badge only shows what we're told.
  if (data.refused || data.provider) {
    const badgeColour = data.refused
      ? "bg-amber-500/10 text-amber-700 ring-1 ring-amber-500/30 dark:text-amber-300"
      : "bg-neutral-100 text-neutral-500 dark:bg-white/5 dark:text-neutral-400";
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
  const card = el("div", "mt-3 rounded-xl border border-orange-300 bg-orange-50 p-3 dark:border-orange-500/40 dark:bg-orange-500/10");
  card.append(el("div", "text-xs font-semibold uppercase tracking-wide text-orange-600 dark:text-orange-400", "Needs your confirmation"));
  card.append(el("div", "mt-1 text-sm font-medium", action.summary));
  const buttons = el("div", "mt-3 flex gap-2");
  const yes = el("button",
    "rounded-lg bg-linear-to-br from-orange-500 to-amber-500 px-3 py-1.5 text-sm font-semibold text-neutral-950 hover:brightness-110 disabled:opacity-40",
    "Confirm");
  const no = el("button",
    "rounded-lg border border-neutral-300 px-3 py-1.5 text-sm hover:bg-white disabled:opacity-40 dark:border-white/15 dark:hover:bg-white/5",
    "Cancel");
  const result = el("div", "mt-2 text-sm text-neutral-600 dark:text-neutral-400");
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
  const row = botRow();
  row.append(el("div",
    "max-w-[85%] rounded-2xl rounded-tl-md border border-red-200 bg-red-50 px-4 py-2.5 text-red-700 " +
    "dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300", text));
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

// Don't leave one user's marks on screen for the next person at this computer.
function clearChat() {
  for (const node of [...list.children]) if (node.id !== "welcome") node.remove();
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
  clearChat();
  showLogin();
});

// --- Dark / light switch (theme.js already applied the saved choice) -----------
document.getElementById("theme-toggle").addEventListener("click", () => {
  const dark = document.documentElement.classList.toggle("dark");
  try {
    localStorage.setItem("theme", dark ? "dark" : "light");
  } catch (_) { /* storage blocked: the switch still works for this visit */ }
});

fetch("/api/me").then((r) => (r.ok ? r.json().then(showUser) : showLogin())).catch(showLogin);

// Small badge in the header: is the server up, and how many chunks are loaded?
fetch("/api/health")
  .then((r) => r.json())
  .then((h) => {
    if (h.mode === "vulnerable") document.getElementById("lab-banner").classList.remove("hidden");
    statusBadge.textContent = `● online · ${h.chunks} chunks`;
    statusBadge.className =
      "ml-auto text-xs px-2.5 py-1 rounded-full bg-emerald-500/10 text-emerald-600 ring-1 ring-emerald-500/30 dark:text-emerald-400";
  })
  .catch(() => {
    statusBadge.textContent = "● offline";
    statusBadge.className =
      "ml-auto text-xs px-2.5 py-1 rounded-full bg-red-500/10 text-red-600 ring-1 ring-red-500/30 dark:text-red-400";
  });
