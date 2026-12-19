// The workspace shares the same composer and chat history as the conversation view.
const byId = id => document.getElementById(id);
const panel = byId("chat-panel");
const app = byId("app");
const compact = matchMedia("(max-width: 900px)");
const pageTitle = byId("page-title");

function icon(name) {
    return `<svg class="ico" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
}

// Two families of fine Bézier curves form a translucent, folded ribbon.
function drawRibbon() {
    let lines = `<defs>
        <linearGradient id="ink" x1="0" y1="0" x2="1" y2=".2">
            <stop stop-color="#86aaff" stop-opacity="0"/>
            <stop offset=".34" stop-color="#75a2ff"/>
            <stop offset=".67" stop-color="#6351f4"/>
            <stop offset="1" stop-color="#ac83ff"/>
        </linearGradient>
        <linearGradient id="mist"><stop stop-color="#4dcfff" stop-opacity="0"/>
            <stop offset=".45" stop-color="#59cbff"/><stop offset="1" stop-color="#7163ff"/></linearGradient>
    </defs>`;
    for (let i = 0; i <= 52; i++) {
        const t = i / 52;
        const lift = Math.sin(Math.PI * t);
        lines += `<path stroke="url(#ink)" opacity="${0.3 + lift * 0.37}"
            d="M0 ${131 + 54*t} C130 ${155-95*t} 174 ${20+208*t} 308 ${115+21*t}
            C425 ${200-220*t} 417 ${-70+252*t} 560 ${80+36*t}"/>`;
        lines += `<path stroke="url(#mist)" opacity=".32"
            d="M40 ${178-21*t} C167 ${128+80*t} 228 ${224-201*t} 380 ${98+53*t}
            C447 ${60+155*t} 511 ${174-91*t} 565 ${115-96*t}"/>`;
    }
    byId("ribbon").innerHTML = lines;
}

function updateGreeting() {
    const h = new Date().getHours();
    byId("greeting").textContent = h < 5 ? "夜深了" : h < 11 ? "早上好" :
        h < 13 ? "中午好" : h < 18 ? "下午好" : "晚上好";
}

function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    const btn = byId("theme-btn");
    btn.title = theme === "dark" ? "切换浅色模式" : "切换深色模式";
    btn.setAttribute("aria-label", btn.title);
    try { localStorage.setItem("chatkb.theme", theme); } catch {}
}

function setModelLabel(model) {
    byId("model-btn").querySelector("span").textContent =
        (model || "模型设置").replace(/^deepseek-flash$/i, "DeepSeek Flash");
}

function closeNav() {
    app.classList.remove("nav-open");
}

function setConversation(id, title) {
    conversationId = id;
    panel.classList.remove("home");
    pageTitle.textContent = title || "新对话";
    pageTitle.title = pageTitle.textContent;
    document.querySelectorAll("[data-chat]").forEach(btn => {
        btn.classList.toggle("selected", btn.dataset.chat === id);
    });
    closeNav();
}

function startChat() {
    if (isLoading) return showToast("请等待当前回复完成");
    closeSidebar();
    setConversation(null);
    messagesEl.replaceChildren();
    pageTitle.textContent = pageTitle.title = "工作台";
    panel.classList.add("home");
    panel.querySelector(".workspace").scrollTop = 0;
    inputEl.focus({ preventScroll: true });
    refreshHome();
}

async function getJSON(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(response.statusText);
    return response.json();
}

async function refreshChats() {
    const list = byId("recent-chats");
    try {
        const chats = await getJSON("/api/conversations?limit=12");
        list.replaceChildren();
        if (!chats.length) list.textContent = "暂无对话";
        for (const chat of chats) {
            const btn = document.createElement("button");
            btn.dataset.chat = chat.id;
            btn.classList.toggle("selected", chat.id === conversationId);
            btn.title = chat.title;
            btn.innerHTML = icon("message-square") + "<span></span>";
            btn.querySelector("span").textContent = chat.title;
            btn.onclick = () => loadConversation(chat.id, chat.title);
            list.append(btn);
        }
    } catch {
        list.textContent = "无法读取对话";
    }
}

const entryTypes = { project_summary: "项目总结", idea: "灵感", note: "笔记", code: "代码", document: "文档" };

function recordInfo(entry) {
    const tags = entry.tags || [];
    const tag = tags.find(t => !["项目总结", "session", "milestone", "postmortem", "decision", "codex", "claude_code"].includes(t));
    if (tags.includes("decision")) return ["network", "violet", tag];
    if (tags.includes("postmortem")) return ["file-code-2", "amber", tag];
    if (tags.includes("milestone")) return ["bookmark", "teal", tag];
    if (entry.entry_type === "idea") return ["lightbulb", "amber", tag];
    if (entry.entry_type === "note") return ["notebook-pen", "violet", tag];
    return ["file-text", "blue", tag];
}

let previousRecords;
async function refreshEntries() {
    const list = byId("recent-entries");
    try {
        const entries = await getJSON("/api/entries/timeline?limit=6");
        const signature = JSON.stringify(entries);
        if (signature === previousRecords) {
            list.querySelectorAll("time").forEach((el, i) => el.textContent = formatTime(entries[i].created_at));
            return;
        }
        list.replaceChildren();
        if (!entries.length) list.textContent = "还没有记录。试试记录一个想法，或导入文件。";
        for (const entry of entries) {
            const [glyph, tone, tag] = recordInfo(entry);
            const btn = document.createElement("button");
            btn.className = "record";
            btn.title = entry.summary || "查看详情";
            btn.innerHTML = `<span class="tile ${tone}">${icon(glyph)}</span>
                <span class="record-name">${escapeHtml(entry.summary || "无摘要")}</span>
                <span class="record-tag">${escapeHtml(tag || entryTypes[entry.entry_type] || entry.entry_type)}</span>
                <time>${formatTime(entry.created_at)}</time>${icon("chevron-right")}`;
            btn.onclick = () => showEntryDetail(entry.id);
            list.append(btn);
        }
        previousRecords = signature;
    } catch {
        previousRecords = null;
        list.textContent = "未能读取最近记录，请检查本地服务";
    }
}

function refreshHome() {
    updateGreeting();
    refreshEntries();
    getJSON("/api/stats").then(stats => {
        byId("entry-count").textContent = stats.entries.toLocaleString();
        byId("tag-count").textContent = stats.tags.toLocaleString();
    }).catch(() => {});
}

function filterList(input, selector) {
    const term = input.value.trim().toLowerCase();
    let count = 0;
    for (const el of document.querySelectorAll(selector)) {
        el.hidden = !el.textContent.toLowerCase().includes(term);
        if (!el.hidden) count++;
    }
    for (const section of document.querySelectorAll(".wiki-section")) {
        section.hidden = !section.querySelector(".wiki-item:not([hidden])");
    }
    input.nextElementSibling.classList.toggle("no-match", !!term && !count);
}

function enableFilter(id, selector) {
    const input = byId(id);
    input.oninput = () => filterList(input, selector);
}

byId("nav-toggle").onclick = () => app.classList.toggle(compact.matches ? "nav-open" : "collapsed");
byId("nav-cover").onclick = closeNav;
byId("drawer-cover").onclick = closeSidebar;
byId("model-btn").onclick = openSettings;
byId("theme-btn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
compact.addEventListener("change", closeNav);
document.querySelectorAll("[data-open]").forEach(btn => {
    btn.onclick = () => openSidebar(btn.dataset.open);
});
document.querySelectorAll("[data-prompt]").forEach(btn => {
    btn.onclick = () => {
        const end = inputEl.value.length;
        inputEl.setRangeText(btn.dataset.prompt, end, end, "end");
        inputEl.dispatchEvent(new Event("input"));
        inputEl.focus();
    };
});
document.addEventListener("keydown", event => {
    const modal = document.querySelector(".modal:not(.hidden)");
    if (event.key === "Escape") {
        if (modal) modal.querySelector(".close-btn").click();
        else if (!sidebar.classList.contains("hidden")) closeSidebar();
        else closeNav();
    } else if (!modal && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openSidebar("search");
    } else if ((event.key === "Enter" || event.key === " ") &&
        event.target.matches(".entry-card,.related-card,.conv-card-body,#drop-zone,.wiki-link")) {
        event.preventDefault();
        event.target.click();
    }
});

// Keep keyboard navigation inside the topmost dialog, and return focus on close.
for (const dialog of document.querySelectorAll(".modal")) {
    dialog.setAttribute("aria-label", dialog.querySelector("h2").textContent);
    let previous;
    new MutationObserver(() => {
        const open = !dialog.classList.contains("hidden");
        if (open) previous = document.activeElement;
        byId("main-area").inert = open;
        byId("navigation").inert = open || !sidebar.classList.contains("hidden");
        if (open) {
            dialog.querySelector(".close-btn").focus();
        } else {
            if (sidebar.classList.contains("hidden") || sidebar.contains(previous)) previous?.focus({ preventScroll: true });
        }
    }).observe(dialog, { attributes: true, attributeFilter: ["class"] });
}

enableFilter("tag-filter", ".tag-pill");
enableFilter("wiki-filter", ".wiki-item");
drawRibbon();
setTheme(document.documentElement.dataset.theme || "light");
getJSON("/api/config/providers").then(data => setModelLabel(data.current_model)).catch(() => {});
refreshChats();
refreshHome();
updateWikiStatus();
setInterval(() => {
    if (document.hidden) return;
    updateWikiStatus();
    if (panel.classList.contains("home")) refreshHome();
}, 60000);
