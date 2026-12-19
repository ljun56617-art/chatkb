/**
 * ChatKB 前端交互逻辑（Phase 4: 体验优化 — 消息操作 + 对话管理 + 搜索高亮）
 */

const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send-btn");
const statsBtn = document.getElementById("stats-btn");
const newChatBtn = document.getElementById("new-chat-btn");
const importBtn = document.getElementById("import-btn");
const sidebar = document.getElementById("sidebar");
const sidebarClose = document.getElementById("sidebar-close");
const statsModal = document.getElementById("stats-modal");
const statsBody = document.getElementById("stats-body");
const entryModal = document.getElementById("entry-modal");
const entryBody = document.getElementById("entry-body");
const importModal = document.getElementById("import-modal");
const importStatus = document.getElementById("import-status");
const dropZone = document.getElementById("drop-zone");
const fileInput = document.getElementById("file-input");
const closeBtn = statsModal.querySelector(".close-btn");
const entryCloseBtn = entryModal.querySelector(".close-btn");
const importCloseBtn = importModal.querySelector(".close-btn");

let conversationId = null;
let isLoading = false;
let currentCategory = "daily"; // daily / code / training

// ==================== Category Tags ====================

document.querySelectorAll(".category-tag").forEach((btn) => {
    btn.addEventListener("click", () => {
        document.querySelectorAll(".category-tag").forEach(b => {
            b.classList.toggle("active", b === btn);
            b.setAttribute("aria-pressed", String(b === btn));
        });
        currentCategory = btn.dataset.category;
    });
});

// ==================== Markdown 配置 ====================

if (typeof marked !== "undefined") {
    marked.setOptions({
        breaks: true,
        gfm: true,
    });
}

function renderMarkdown(text) {
    if (typeof marked !== "undefined") {
        try {
            return DOMPurify.sanitize(marked.parse(text), { USE_PROFILES: { html: true } });
        } catch (e) {
            return escapeHtml(text).replace(/\n/g, "<br>");
        }
    }
    return escapeHtml(text).replace(/\n/g, "<br>");
}

function addCodeCopyButtons(container) {
    container.querySelectorAll("pre").forEach((pre) => {
        if (pre.parentElement && pre.parentElement.classList.contains("pre-wrapper")) return;
        const wrapper = document.createElement("div");
        wrapper.className = "pre-wrapper";
        pre.parentNode.insertBefore(wrapper, pre);
        wrapper.appendChild(pre);
        const btn = document.createElement("button");
        btn.className = "code-copy-btn";
        btn.textContent = "复制";
        btn.addEventListener("click", async () => {
            const code = pre.querySelector("code");
            const text = (code || pre).textContent;
            try {
                await navigator.clipboard.writeText(text);
                btn.textContent = "已复制 ✓";
                setTimeout(() => (btn.textContent = "复制"), 1500);
            } catch (e) {
                btn.textContent = "失败";
                setTimeout(() => (btn.textContent = "复制"), 1500);
            }
        });
        wrapper.appendChild(btn);
    });
}

function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML.replaceAll('"', "&quot;");
}

// ==================== 消息渲染 ====================

const CATEGORY_LABELS = { daily: "日常", code: "代码", training: "培训" };

function addMessage(role, content, msgId, category) {
    if (panel.classList.contains("home")) setConversation(null);
    const div = document.createElement("div");
    div.className = `message ${role}`;
    if (msgId) div.dataset.msgId = msgId;
    div.dataset.rawContent = content;

    const avatar = document.createElement("div");
    avatar.className = "avatar";
    avatar.textContent = role === "user" ? "我" : "";

    const bubble = document.createElement("div");
    bubble.className = "bubble";

    if (role === "user") {
        bubble.textContent = content;
        if (category) {
            const badge = document.createElement("span");
            badge.className = `category-badge category-${category}`;
            badge.textContent = CATEGORY_LABELS[category] || category;
            bubble.prepend(badge);
        }
    } else {
        bubble.innerHTML = renderMarkdown(content);
        addCodeCopyButtons(bubble);
    }

    // 消息操作按钮
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    if (role === "user") {
        actions.innerHTML = `
            <button class="msg-act-btn" data-action="edit" title="编辑">${icon("pencil")}</button>
            <button class="msg-act-btn" data-action="copy" title="复制">${icon("copy")}</button>
            <button class="msg-act-btn" data-action="delete" title="删除">${icon("trash-2")}</button>
        `;
    } else {
        actions.innerHTML = `
            <button class="msg-act-btn" data-action="save" title="保存到知识库">${icon("bookmark")}</button>
            <button class="msg-act-btn" data-action="copy" title="复制">${icon("copy")}</button>
            <button class="msg-act-btn" data-action="delete" title="删除">${icon("trash-2")}</button>
        `;
    }
    actions.addEventListener("click", (e) => {
        const btn = e.target.closest(".msg-act-btn");
        if (btn) handleMsgAction(btn.dataset.action, div);
    });

    div.appendChild(avatar);
    div.appendChild(bubble);
    div.appendChild(actions);
    messagesEl.appendChild(div);
    scrollToBottom();
    return bubble;
}

async function handleMsgAction(action, msgEl) {
    const content = msgEl.dataset.rawContent;
    const msgId = msgEl.dataset.msgId;
    const role = msgEl.classList.contains("user") ? "user" : "assistant";

    switch (action) {
        case "copy":
            try {
                await navigator.clipboard.writeText(content);
                showToast("已复制到剪贴板");
            } catch {
                showToast("复制失败", true);
            }
            break;

        case "edit":
            inputEl.value = content;
            inputEl.style.height = "auto";
            inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
            inputEl.focus();
            showToast("消息已填入输入框");
            break;

        case "save":
            try {
                const resp = await fetch("/api/entries/quick-save", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ content, source: "chat" }),
                });
                if (!resp.ok) throw new Error("Save failed");
                const entry = await resp.json();
                showToast(`已保存到知识库: ${entry.summary || "OK"}`);
            } catch {
                showToast("保存失败", true);
            }
            break;

        case "delete":
            if (!confirm("确认删除这条消息？")) return;
            if (msgId && conversationId) {
                try {
                    await fetch(`/api/conversations/${conversationId}/messages/${msgId}`, {
                        method: "DELETE",
                    });
                } catch { /* ignore */ }
            }
            msgEl.style.animation = "fadeOut 0.2s ease";
            setTimeout(() => msgEl.remove(), 200);
            break;
    }
}

function showToast(text, isError) {
    let toast = document.getElementById("toast");
    if (!toast) {
        toast = document.createElement("div");
        toast.id = "toast";
        document.body.appendChild(toast);
    }
    toast.textContent = text;
    toast.className = "toast show" + (isError ? " toast-error" : "");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => { toast.className = "toast"; }, 2000);
}

function addLoading() {
    const div = document.createElement("div");
    div.className = "message assistant";
    div.id = "loading-msg";

    const avatar = document.createElement("div");
    avatar.className = "avatar";

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.innerHTML = '<div class="typing"><span></span><span></span><span></span></div>';

    div.appendChild(avatar);
    div.appendChild(bubble);
    messagesEl.appendChild(div);
    scrollToBottom();
}

function removeLoading() {
    const el = document.getElementById("loading-msg");
    if (el) el.remove();
}

function scrollToBottom() {
    const chatArea = document.getElementById("chat-area");
    chatArea.scrollTop = chatArea.scrollHeight;
}

// ==================== API 调用（流式） ====================

async function sendMessage() {
    const text = inputEl.value.trim();
    if (!text || isLoading) return;

    isLoading = true;
    if (!conversationId) setConversation(null, text.slice(0, 50));
    sendBtn.disabled = true;
    inputEl.value = "";
    inputEl.style.height = "auto";

    addMessage("user", text, null, currentCategory);
    addLoading();

    try {
        const resp = await fetch("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                message: text,
                conversation_id: conversationId,
                category: currentCategory,
            }),
        });

        if (!resp.ok) {
            const err = await resp.json().catch(() => ({ detail: resp.statusText }));
            throw new Error(err.detail || "Request failed");
        }

        const data = await resp.json();
        setConversation(data.conversation_id, pageTitle.textContent);
        refreshChats();
        removeLoading();
        addMessage("assistant", data.reply, null);
    } catch (err) {
        removeLoading();
        addMessage(
            "assistant",
            `连接错误: ${err.message}\n\n请检查后端服务是否运行。`
        );
    } finally {
        isLoading = false;
        sendBtn.disabled = false;
        inputEl.focus();
        refreshMessageIds();
    }
}

// ==================== 统计弹窗 ====================

async function loadStats() {
    statsBody.innerHTML = "加载中…";
    closeNav();
    statsModal.classList.remove("hidden");

    try {
        const [statsResp, tagsResp] = await Promise.all([
            fetch("/api/stats"),
            fetch("/api/tags"),
        ]);

        const stats = await statsResp.json();
        const tags = await tagsResp.json();

        const topTags = tags.filter(t => t.count > 0).sort((a, b) => b.count - a.count).slice(0, 12);
        const types = Object.entries(stats.by_type || {}).sort((a, b) => b[1] - a[1]);
        statsBody.innerHTML = `
            <div class="totals">
                <div>知识记录<strong>${stats.entries.toLocaleString()}</strong></div>
                <div>使用中的标签<strong>${stats.tags.toLocaleString()}</strong></div>
            </div>
            ${types.length ? "<h3>记录分布</h3>" : ""}
            ${types.map(([type, count]) => `
                <div class="stat-item">
                    <span>${escapeHtml(entryTypes[type] || type)}</span>
                    <progress value="${count}" max="${stats.entries || 1}"></progress>
                    <span>${count}</span>
                </div>`).join("")}
            <div class="section-heading">
                <h3>常用标签</h3>
                <button id="all-tags">查看全部 ${icon("arrow-right")}</button>
            </div>
            ${topTags.map(t => `<span class="tag">#${escapeHtml(t.name)} · ${t.count}</span>`).join(" ")}`;
        byId("all-tags").onclick = () => {
            statsModal.classList.add("hidden");
            byId("tag-filter").value = "";
            openSidebar("tags");
            byId("tag-filter").focus();
        };
    } catch (err) {
        statsBody.innerHTML = `加载失败：${escapeHtml(err.message)}`;
    }
}

// ==================== 知识浏览器 ====================

async function loadTimeline(limit = 50) {
    const list = document.getElementById("timeline-list");
    if (limit === 50) list.innerHTML = "加载中…";
    try {
        const entries = await getJSON("/api/entries/timeline?limit=" + limit);
        if (entries.length === 0) {
            list.innerHTML = '<div class="empty-hint">暂无知识条目</div>';
            return;
        }
        list.innerHTML = entries.map((e) => `
            <div class="entry-card" tabindex="0" role="button" data-id="${e.id}">
                <div class="entry-summary">${escapeHtml(e.summary || "(无摘要)")}</div>
                <div class="entry-meta">
                    <span class="entry-type">${escapeHtml(entryTypes[e.entry_type] || e.entry_type)}</span>
                    <span class="entry-time">${formatTime(e.created_at)}</span>
                </div>
                <div class="entry-tags">
                    ${(e.tags || []).map((t) => `<span class="tag">#${escapeHtml(t)}</span>`).join(" ")}
                </div>
            </div>
        `).join("");

        list.querySelectorAll(".entry-card").forEach((card) => {
            card.addEventListener("click", () => showEntryDetail(card.dataset.id));
        });
        if (entries.length === limit) {
            const more = document.createElement("button");
            more.className = "load-more";
            more.textContent = "加载更多";
            more.onclick = () => {
                more.disabled = true;
                loadTimeline(limit + 50);
            };
            list.append(more);
        }
    } catch (err) {
        list.innerHTML = `加载失败: ${escapeHtml(err.message)}`;
    }
}

async function loadTagCloud() {
    const cloud = document.getElementById("tag-cloud");
    byId("tag-entries").replaceChildren();
    cloud.innerHTML = "加载中...";
    try {
        const resp = await fetch("/api/tags");
        const tags = await resp.json();
        if (tags.length === 0) {
            cloud.innerHTML = '<div class="empty-hint">暂无标签</div>';
            return;
        }
        cloud.innerHTML = tags
            .filter((t) => t.count > 0)
            .map((t) => `<button class="tag-pill" data-tag="${escapeHtml(t.name)}">#${escapeHtml(t.name)} <small>(${t.count})</small></button>`)
            .join(" ");

        byId("tag-filter").oninput();
        cloud.querySelectorAll(".tag-pill").forEach((pill) => {
            pill.addEventListener("click", () => loadTagEntries(pill.dataset.tag));
        });
    } catch (err) {
        cloud.innerHTML = `加载失败: ${escapeHtml(err.message)}`;
    }
}

async function loadTagEntries(tagName) {
    const list = document.getElementById("tag-entries");
    list.innerHTML = "加载中...";
    document.querySelectorAll(".tag-pill").forEach((p) => p.classList.remove("active"));
    document.querySelector(`.tag-pill[data-tag="${CSS.escape(tagName)}"]`)?.classList.add("active");

    try {
        // The timeline endpoint takes a limit only. Older tags may occur outside the first 100 records.
        const stats = await getJSON("/api/stats");
        const allEntries = await getJSON("/api/entries/timeline?limit=" + stats.entries);
        if (document.querySelector(".tag-pill.active")?.dataset.tag !== tagName) return;
        const filtered = allEntries.filter((e) => e.tags && e.tags.includes(tagName));

        if (filtered.length === 0) {
            list.innerHTML = '<div class="empty-hint">该标签下暂无条目</div>';
            return;
        }
        list.innerHTML = filtered.map((e) => `
            <div class="entry-card" tabindex="0" role="button" data-id="${e.id}">
                <div class="entry-summary">${escapeHtml(e.summary || "(无摘要)")}</div>
                <div class="entry-meta">
                    <span class="entry-type">${escapeHtml(entryTypes[e.entry_type] || e.entry_type)}</span>
                    <span class="entry-time">${formatTime(e.created_at)}</span>
                </div>
            </div>
        `).join("");

        list.querySelectorAll(".entry-card").forEach((card) => {
            card.addEventListener("click", () => showEntryDetail(card.dataset.id));
        });
    } catch (err) {
        list.innerHTML = `加载失败: ${escapeHtml(err.message)}`;
    }
}

async function showEntryDetail(entryId) {
    entryBody.scrollTop = 0;
    entryBody.innerHTML = "加载中...";
    entryModal.classList.remove("hidden");

    try {
        const [entryResp, relatedResp] = await Promise.all([
            fetch(`/api/entries/${entryId}`),
            fetch(`/api/entries/${entryId}/related?limit=5`),
        ]);
        const entry = await entryResp.json();
        const related = await relatedResp.json();

        let html = `
            <div class="detail-section">
                <div class="detail-actions">
                    <a href="/api/export/${entryId}" class="export-btn" download>导出 Markdown</a>
                </div>
                <div class="detail-meta">
                    <span class="entry-type">${escapeHtml(entryTypes[entry.entry_type] || entry.entry_type)}</span>
                    <span class="entry-time">${formatTime(entry.created_at)}</span>
                    ${entry.source ? `<span class="entry-source">来源: ${escapeHtml(entry.source)}</span>` : ""}
                </div>
                ${entry.summary ? `<div class="detail-summary">${escapeHtml(entry.summary)}</div>` : ""}
                <div class="detail-content">${renderMarkdown(entry.content)}</div>
                <div class="detail-tags">
                    ${(entry.tags || []).map((t) => `<span class="tag">#${escapeHtml(t)}</span>`).join(" ")}
                </div>
            </div>
        `;

        if (related.length > 0) {
            html += `
                <div class="detail-section">
                    <h3>相关知识</h3>
                    <div class="related-list">
                        ${related.map((r) => `
                            <div class="related-card" tabindex="0" role="button" data-id="${r.id}">
                                <div class="related-summary">${escapeHtml(r.summary || "(无摘要)")}</div>
                                <div class="related-meta">
                                    <span class="relation-badge">${escapeHtml(r.relation || "similar")}</span>
                                    ${r.reason ? `<span class="related-reason">${escapeHtml(r.reason)}</span>` : ""}
                                </div>
                            </div>
                        `).join("")}
                    </div>
                </div>
            `;
        }

        html += `<div class="detail-id">ID: ${escapeHtml(entry.id)}</div>`;
        entryBody.innerHTML = html;
        addCodeCopyButtons(entryBody);

        entryBody.querySelectorAll(".related-card").forEach((card) => {
            card.addEventListener("click", () => showEntryDetail(card.dataset.id));
        });
    } catch (err) {
        entryBody.innerHTML = `加载失败: ${escapeHtml(err.message)}`;
    }
}

function formatTime(isoStr) {
    if (!isoStr) return "";
    try {
        const d = new Date(isoStr);
        const now = new Date();
        const diffMs = now - d;
        const diffMin = Math.floor(diffMs / 60000);
        if (diffMin < 1) return "刚刚";
        if (diffMin < 60) return `${diffMin}分钟前`;
        const diffHour = Math.floor(diffMin / 60);
        if (diffHour < 24) return `${diffHour}小时前`;
        const diffDay = Math.floor(diffHour / 24);
        if (diffDay < 7) return `${diffDay}天前`;
        return d.toLocaleDateString("zh-CN");
    } catch {
        return isoStr.slice(0, 10);
    }
}

let drawerTrigger;
function openSidebar(tabName) {
    if (sidebar.classList.contains("hidden")) drawerTrigger = document.activeElement;
    closeNav();
    sidebar.classList.remove("hidden");
    panel.inert = true;
    byId("navigation").inert = true;
    sidebarClose.focus();
    switchTab(tabName);
}

function closeSidebar() {
    sidebar.classList.add("hidden");
    panel.inert = false;
    byId("navigation").inert = false;
    if (drawerTrigger?.getClientRects().length) drawerTrigger.focus({ preventScroll: true });
    else byId("nav-toggle").focus({ preventScroll: true });
    drawerTrigger = null;
}

function switchTab(tabName) {
    document.querySelectorAll(".tab-btn,.tab-content").forEach(el => {
        el.classList.toggle("active", el.dataset.tab === tabName || el.id === "tab-" + tabName);
    });
    if (tabName === "timeline") loadTimeline();
    if (tabName === "tags") loadTagCloud();
    if (tabName === "history") loadConversationList();
    if (tabName === "wiki") loadWikiTree();
    if (tabName === "search") searchInput.focus();
}

// ==================== 对话历史 ====================

async function loadConversationList() {
    const list = document.getElementById("history-list");
    list.innerHTML = "加载中...";
    try {
        const resp = await fetch("/api/conversations?limit=30");
        const convs = await resp.json();
        if (convs.length === 0) {
            list.innerHTML = '<div class="empty-hint">暂无对话记录</div>';
            return;
        }
        list.innerHTML = convs.map((c) => `
            <div class="conv-card ${c.id === conversationId ? "conv-active" : ""}" data-id="${c.id}">
                <div class="conv-card-body" tabindex="0" role="button">
                    <div class="conv-title">${escapeHtml(c.title)}</div>
                    <div class="conv-meta">
                        <span class="conv-count">${c.msg_count} 条消息</span>
                        <span class="entry-time">${formatTime(c.started_at)}</span>
                    </div>
                </div>
                <div class="conv-actions">
                    <button class="conv-act-btn" data-action="rename" title="重命名">${icon("pencil")}</button>
                    <button class="conv-act-btn" data-action="delete" title="删除">${icon("trash-2")}</button>
                </div>
            </div>
        `).join("");

        list.querySelectorAll(".conv-card").forEach((card) => {
            card.querySelector(".conv-card-body").addEventListener("click", () => {
                loadConversation(card.dataset.id, card.querySelector(".conv-title").textContent);
            });
            card.querySelectorAll(".conv-act-btn").forEach((btn) => {
                btn.addEventListener("click", (e) => {
                    e.stopPropagation();
                    handleConvAction(btn.dataset.action, card.dataset.id, card);
                });
            });
        });
    } catch (err) {
        list.innerHTML = `加载失败: ${escapeHtml(err.message)}`;
    }
}

async function handleConvAction(action, convId, cardEl) {
    if (action === "rename") {
        const currentTitle = cardEl.querySelector(".conv-title").textContent;
        const newTitle = prompt("重命名对话：", currentTitle);
        if (!newTitle || !newTitle.trim() || newTitle.trim() === currentTitle) return;

        try {
            const resp = await fetch(`/api/conversations/${convId}`, {
                method: "PATCH",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ title: newTitle.trim() }),
            });
            if (!resp.ok) throw new Error();
            cardEl.querySelector(".conv-title").textContent = newTitle.trim();
            if (convId === conversationId) pageTitle.textContent = pageTitle.title = newTitle.trim();
            refreshChats();
            showToast("已重命名");
        } catch {
            showToast("重命名失败", true);
        }
    } else if (action === "delete") {
        if (isLoading) return showToast("请等待当前回复完成");
        if (!confirm("确认删除这个对话？")) return;

        try {
            const resp = await fetch(`/api/conversations/${convId}`, {
                method: "DELETE",
            });
            if (!resp.ok) throw new Error();
            cardEl.style.animation = "fadeOut 0.2s ease";
            setTimeout(() => cardEl.remove(), 200);

            if (conversationId === convId) startChat();
            refreshChats();
            showToast("对话已删除");
        } catch {
            showToast("删除失败", true);
        }
    }
}

async function loadConversation(convId, title) {
    if (isLoading) return showToast("请等待当前回复完成");
    isLoading = true;
    try {
        const resp = await fetch(`/api/conversations/${convId}/messages`);
        if (!resp.ok) throw new Error("Failed to load conversation");
        const messages = await resp.json();

        closeSidebar();
        setConversation(convId, title);
        messagesEl.innerHTML = "";

        for (const msg of messages) {
            addMessage(msg.role, msg.content, msg.id);
        }

        // 去掉页面加载的 fadeIn 动画，避免闪烁
        messagesEl.querySelectorAll(".message").forEach((el) => {
            el.style.animation = "none";
        });

        scrollToBottom();

        // 更新侧栏选中状态
        document.querySelectorAll(".conv-card").forEach((card) => {
            card.classList.toggle("conv-active", card.dataset.id === convId);
        });
    } catch (err) {
        showToast("对话加载失败", true);
    } finally {
        isLoading = false;
    }
}

async function refreshMessageIds() {
    if (!conversationId) return;
    const id = conversationId;
    try {
        const msgs = await getJSON("/api/conversations/" + id + "/messages");
        if (conversationId !== id) return;
        const elements = [...messagesEl.querySelectorAll(".message[data-raw-content]")];
        for (const msg of msgs.reverse()) {
            const el = elements.findLast(item => !item.dataset.msgId &&
                item.dataset.rawContent === msg.content && item.classList.contains(msg.role));
            if (el) el.dataset.msgId = msg.id;
        }
    } catch { /* Imported files and health reports have no persisted message IDs. */ }
}

// ==================== 搜索（关键词高亮） ====================

let searchTimer = null;

function escapeRegex(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightText(text, query) {
    if (!query) return escapeHtml(text);
    const escaped = escapeHtml(text);
    const terms = query.split(/\s+/).filter((t) => t.length > 0);
    let result = escaped;
    for (const term of terms) {
        const regex = new RegExp(`(${escapeRegex(term)})`, "gi");
        result = result.replace(regex, "<mark>$1</mark>");
    }
    return result;
}

async function doSearch(query) {
    const resultsEl = document.getElementById("search-results");
    if (!query.trim()) {
        resultsEl.innerHTML = '<div class="empty-hint">输入关键词搜索知识库</div>';
        return;
    }

    resultsEl.innerHTML = "搜索中...";
    try {
        const resp = await fetch(`/api/search?q=${encodeURIComponent(query)}&limit=20`);
        const entries = await resp.json();
        if (query !== searchInput.value) return;
        if (entries.length === 0) {
            resultsEl.innerHTML = '<div class="empty-hint">未找到匹配结果</div>';
            return;
        }
        resultsEl.innerHTML = entries.map((e) => `
            <div class="entry-card" tabindex="0" role="button" data-id="${e.id}">
                <div class="entry-summary">${highlightText(e.summary || "(无摘要)", query)}</div>
                <div class="entry-meta">
                    <span class="entry-type">${escapeHtml(entryTypes[e.entry_type] || e.entry_type)}</span>
                    <span class="entry-time">${formatTime(e.created_at)}</span>
                </div>
                <div class="search-snippet">${highlightText((e.content || "").slice(0, 120), query)}${(e.content || "").length > 120 ? "..." : ""}</div>
                <div class="entry-tags">
                    ${(e.tags || []).map((t) => `<span class="tag">#${escapeHtml(t)}</span>`).join(" ")}
                </div>
            </div>
        `).join("");

        resultsEl.querySelectorAll(".entry-card").forEach((card) => {
            card.addEventListener("click", () => showEntryDetail(card.dataset.id));
        });
    } catch (err) {
        resultsEl.innerHTML = `搜索失败: ${escapeHtml(err.message)}`;
    }
}

// ==================== 文件导入 ====================

function openImportModal() {
    importModal.classList.remove("hidden");
    importStatus.classList.add("hidden");
    importStatus.innerHTML = "";
}

function closeImportModal() {
    importModal.classList.add("hidden");
}

async function handleFileImport(file) {
    const maxSize = 20 * 1024 * 1024; // 20MB
    if (file.size > maxSize) {
        importStatus.classList.remove("hidden");
        importStatus.innerHTML = '<div class="import-error">文件过大，请选择 20MB 以内的文件</div>';
        return;
    }

    const allowed = [".pdf", ".md", ".markdown", ".txt", ".text"];
    const ext = "." + file.name.split(".").pop().toLowerCase();
    if (!allowed.includes(ext)) {
        importStatus.classList.remove("hidden");
        importStatus.innerHTML = '<div class="import-error">不支持的文件格式。支持: PDF, Markdown, 文本文件</div>';
        return;
    }

    importStatus.classList.remove("hidden");
    importStatus.innerHTML = '<div class="import-loading">正在导入并处理文件...</div>';

    const formData = new FormData();
    formData.append("file", file);

    try {
        const resp = await fetch("/api/import", {
            method: "POST",
            body: formData,
        });

        if (!resp.ok) {
            const err = await resp.json();
            throw new Error(err.detail || "Import failed");
        }

        const entry = await resp.json();
        importStatus.innerHTML = `
            <div class="import-success">
                导入成功！
                <div class="import-result">
                    <strong>${escapeHtml(entry.summary || file.name)}</strong><br>
                    <small>类型: ${escapeHtml(entry.entry_type || "note")} | 标签: ${(entry.tags || []).map(t => "#" + escapeHtml(t)).join(" ")}</small>
                </div>
                <button class="import-done-btn" onclick="closeImportModal()">完成</button>
            </div>
        `;

        // Notify chat
        addMessage("assistant", `文件「${escapeHtml(file.name)}」已成功导入知识库。\n\n**摘要**: ${entry.summary || "(无)"}\n**标签**: ${(entry.tags || []).map(t => "#" + t).join(" ")}`);
    } catch (err) {
        importStatus.innerHTML = `<div class="import-error">导入失败: ${escapeHtml(err.message)}</div>`;
    }
}

// ==================== 模型设置 ====================

const settingsBtn = document.getElementById("settings-btn");
const settingsModal = document.getElementById("settings-modal");
const settingsCloseBtn = settingsModal.querySelector(".close-btn");
const providerSelect = document.getElementById("provider-select");
const modelSelect = document.getElementById("model-select");
const apiKeyStatus = document.getElementById("api-key-status");
const settingsSaveBtn = document.getElementById("settings-save-btn");
const apiKeyGroup = document.getElementById("api-key-group");
const apiKeyInput = document.getElementById("api-key-input");
const apiKeyLabel = document.getElementById("api-key-label");
const apiKeyToggle = document.getElementById("api-key-toggle");

let providersData = null;

apiKeyToggle.addEventListener("click", () => {
    const isPassword = apiKeyInput.type === "password";
    apiKeyInput.type = isPassword ? "text" : "password";
    apiKeyToggle.innerHTML = icon(isPassword ? "eye-off" : "eye");
});

async function openSettings() {
    closeNav();
    settingsModal.classList.remove("hidden");
    apiKeyInput.value = "";
    settingsSaveBtn.disabled = true;

    try {
        const resp = await fetch("/api/config/providers");
        const data = await resp.json();
        providersData = data;

        // Populate provider select
        providerSelect.innerHTML = "";
        for (const name of Object.keys(data.providers)) {
            const opt = document.createElement("option");
            opt.value = name;
            opt.textContent = name;
            providerSelect.appendChild(opt);
        }
        providerSelect.value = data.current_provider;

        if (data.current_provider === "ollama") {
            await loadOllamaModels();
            // Try to select current model
            if (data.current_model) modelSelect.value = data.current_model;
        } else {
            updateModelOptions(data.current_provider, data.current_model);
        }
        updateApiKeyHint(data.current_provider);
        settingsSaveBtn.disabled = false;
    } catch (err) {
        settingsSaveBtn.disabled = true;
        showToast("无法读取模型设置", true);
    }
}

function updateModelOptions(provider, selectedModel) {
    if (!providersData) return;
    const conf = providersData.providers[provider];
    const models = conf ? conf.models || [] : [];

    modelSelect.innerHTML = "";
    if (models.length === 0) {
        const opt = document.createElement("option");
        opt.value = selectedModel || "";
        opt.textContent = selectedModel || "(custom)";
        modelSelect.appendChild(opt);
    } else {
        for (const m of models) {
            const opt = document.createElement("option");
            opt.value = m;
            opt.textContent = m;
            modelSelect.appendChild(opt);
        }
        // Select current model if it's in the list, otherwise select first
        if (models.includes(selectedModel)) {
            modelSelect.value = selectedModel;
        }
    }
}

function updateApiKeyHint(provider) {
    if (!providersData) return;
    const conf = providersData.providers[provider];
    if (!conf) {
        apiKeyStatus.innerHTML = "";
        apiKeyGroup.classList.add("hidden");
        return;
    }

    if (provider === "ollama") {
        apiKeyStatus.innerHTML = '<span class="key-ok">本地模型，无需 API Key</span>';
        apiKeyGroup.classList.add("hidden");
    } else {
        // Show API key input
        apiKeyGroup.classList.remove("hidden");
        apiKeyLabel.textContent = conf.api_key_env || "API Key";
        apiKeyInput.value = "";
        apiKeyInput.type = "password";
        apiKeyToggle.innerHTML = icon("eye");

        if (conf.api_key_set) {
            apiKeyInput.placeholder = conf.api_key_preview || "已配置，留空保持不变";
            apiKeyStatus.innerHTML = '<span class="key-ok">API Key 已配置，留空保持不变</span>';
        } else {
            apiKeyInput.placeholder = "粘贴你的 API Key...";
            apiKeyStatus.innerHTML = `<span class="key-missing">未配置，请在下方填写</span>`;
        }
    }
}

providerSelect.addEventListener("change", async () => {
    const provider = providerSelect.value;
    if (provider === "ollama") {
        await loadOllamaModels();
    } else {
        updateModelOptions(provider, "");
    }
    updateApiKeyHint(provider);
});

async function loadOllamaModels() {
    modelSelect.innerHTML = '<option value="">加载中...</option>';
    try {
        const resp = await fetch("/api/config/ollama-models");
        const data = await resp.json();
        modelSelect.innerHTML = "";
        if (data.models && data.models.length > 0) {
            for (const m of data.models) {
                const opt = document.createElement("option");
                opt.value = m;
                opt.textContent = m;
                modelSelect.appendChild(opt);
            }
        } else {
            const opt = document.createElement("option");
            opt.value = "";
            opt.textContent = data.error ? "(Ollama 未运行)" : "(无已安装模型)";
            modelSelect.appendChild(opt);
        }
    } catch {
        modelSelect.innerHTML = '<option value="">(无法连接 Ollama)</option>';
    }
}

async function saveSettings() {
    const provider = providerSelect.value;
    const model = modelSelect.value;
    if (!provider || !model) return;

    settingsSaveBtn.disabled = true;
    settingsSaveBtn.textContent = "保存中...";

    try {
        // Save API key first if provided
        const newKey = apiKeyInput.value.trim();
        if (newKey && provider !== "ollama") {
            const keyResp = await fetch("/api/config/api-key", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ provider, api_key: newKey }),
            });
            if (!keyResp.ok) {
                const err = await keyResp.json();
                throw new Error(err.detail || "Failed to save API key");
            }
        }

        // Save provider + model
        const resp = await fetch("/api/config", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ provider, model }),
        });

        if (!resp.ok) {
            const err = await resp.json();
            throw new Error(err.detail || "Save failed");
        }

        showToast(`已切换到 ${provider} / ${model}`);
        setModelLabel(model);
        settingsModal.classList.add("hidden");
    } catch (err) {
        showToast(`保存失败: ${err.message}`, true);
    } finally {
        settingsSaveBtn.disabled = false;
        settingsSaveBtn.textContent = "保存";
    }
}

settingsBtn.addEventListener("click", openSettings);
settingsSaveBtn.addEventListener("click", saveSettings);
settingsCloseBtn.addEventListener("click", () => settingsModal.classList.add("hidden"));
settingsModal.addEventListener("click", (e) => {
    if (e.target === settingsModal) settingsModal.classList.add("hidden");
});

// ==================== 事件绑定 ====================

sendBtn.addEventListener("click", sendMessage);

inputEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        sendMessage();
    }
});

inputEl.addEventListener("input", () => {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 120) + "px";
});

statsBtn.addEventListener("click", loadStats);
closeBtn.addEventListener("click", () => statsModal.classList.add("hidden"));
statsModal.addEventListener("click", (e) => {
    if (e.target === statsModal) statsModal.classList.add("hidden");
});

sidebarClose.addEventListener("click", closeSidebar);

entryCloseBtn.addEventListener("click", () => entryModal.classList.add("hidden"));
entryModal.addEventListener("click", (e) => {
    if (e.target === entryModal) entryModal.classList.add("hidden");
});

// Import modal
importBtn.addEventListener("click", openImportModal);
importCloseBtn.addEventListener("click", closeImportModal);
importModal.addEventListener("click", (e) => {
    if (e.target === importModal) closeImportModal();
});

// Drag and drop
dropZone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => {
    if (e.target.files.length > 0) {
        handleFileImport(e.target.files[0]);
        e.target.value = "";
    }
});

dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
});
dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drag-over");
});
dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    if (e.dataTransfer.files.length > 0) {
        handleFileImport(e.dataTransfer.files[0]);
    }
});

document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

// 搜索输入
const searchInput = document.getElementById("search-input");
if (searchInput) {
    searchInput.addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => doSearch(searchInput.value), 300);
    });
    searchInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            clearTimeout(searchTimer);
            doSearch(searchInput.value);
        }
    });
}

newChatBtn.addEventListener("click", () => startChat());

// ==================== Wiki 功能 ====================

async function loadWikiTree() {
    const tree = document.getElementById("wiki-tree");
    const pageView = document.getElementById("wiki-page-view");
    byId("wiki-filter").hidden = false;
    tree.classList.remove("hidden");
    pageView.classList.add("hidden");
    tree.innerHTML = "加载中...";

    try {
        const resp = await fetch("/api/wiki/pages");
        const data = await resp.json();

        const groups = [
            ["概念", "file-text", data.concepts],
            ["实体", "tags", data.entities],
            ["其他", "book-open", data.other],
        ];
        tree.innerHTML = groups.filter(([, , pages]) => pages?.length).map(([label, glyph, pages]) => `
            <section class="wiki-section">
                <h3 class="wiki-section-title">${label} · ${pages.length}</h3>
                ${pages.map(p => `<button class="wiki-item" data-path="${escapeHtml(p.path)}">
                    ${icon(glyph)}<span>${escapeHtml(p.title)}</span></button>`).join("")}
            </section>`).join("") || '<div class="empty-hint">暂无 Wiki 页面</div>';
        byId("wiki-filter").oninput();

        // 点击页面打开详情
        tree.querySelectorAll(".wiki-item").forEach((item) => {
            item.addEventListener("click", () => {
                loadWikiPage(item.dataset.path);
            });
        });
    } catch (err) {
        tree.innerHTML = `<div class="empty-hint">加载失败: ${escapeHtml(err.message)}</div>`;
    }
}

async function loadWikiPage(path) {
    const tree = document.getElementById("wiki-tree");
    const pageView = document.getElementById("wiki-page-view");
    const content = document.getElementById("wiki-page-content");

    byId("wiki-filter").hidden = true;
    tree.classList.add("hidden");
    byId("tab-wiki").scrollTop = 0;
    pageView.classList.remove("hidden");
    content.innerHTML = "加载中...";

    try {
        const resp = await fetch(`/api/wiki/page?path=${encodeURIComponent(path)}`);
        if (!resp.ok) throw new Error("页面不存在");
        const data = await resp.json();

        // 渲染 markdown，处理 [[wiki链接]]
        let md = data.content;
        md = md.replace(/\[\[([^\]]+)\]\]/g, '<span class="wiki-link" tabindex="0" role="button" data-query="$1">$1</span>');
        content.innerHTML = renderMarkdown(md);
        addCodeCopyButtons(content);

        // wiki 内链点击
        content.querySelectorAll(".wiki-link").forEach((link) => {
            link.addEventListener("click", () => {
                // 搜索对应的 wiki 页面
                searchAndOpenWikiPage(link.dataset.query);
            });
        });
    } catch (err) {
        content.innerHTML = `<div class="empty-hint">加载失败: ${escapeHtml(err.message)}</div>`;
    }
}

async function searchAndOpenWikiPage(query) {
    try {
        const resp = await fetch("/api/wiki/pages");
        const data = await resp.json();
        const all = [...(data.concepts || []), ...(data.entities || []), ...(data.other || [])];
        const match = all.find((p) => p.title.toLowerCase().includes(query.toLowerCase()));
        if (match) {
            loadWikiPage(match.path);
        } else {
            showToast(`未找到 Wiki 页面: ${query}`);
        }
    } catch (err) {
        showToast("搜索 Wiki 失败");
    }
}

// Wiki 返回按钮
document.getElementById("wiki-back-btn").addEventListener("click", () => {
    loadWikiTree();
});

// Wiki 状态栏
async function updateWikiStatus() {
    try {
        const stats = await getJSON("/api/wiki/stats");
        byId("wiki-count").textContent = stats.total_pages.toLocaleString();
        byId("wiki-status-bar").classList.remove("offline");
        byId("wiki-status-text").textContent = stats.last_updated
            ? "Wiki 更新于 " + timeSince(stats.last_updated) : "Wiki 暂无文章";
    } catch {
        byId("wiki-status-bar").classList.add("offline");
        byId("wiki-status-text").textContent = "Wiki 状态未知";
    }
}

function timeSince(isoStr) {
    const date = new Date(isoStr);
    const now = new Date();
    const seconds = Math.floor((now - date) / 1000);
    if (seconds < 60) return "刚刚";
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}分钟前`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours}小时前`;
    const days = Math.floor(hours / 24);
    return `${days}天前`;
}

// 健康检查按钮
document.getElementById("health-check-btn").addEventListener("click", async () => {
    closeNav();
    const btn = document.getElementById("health-check-btn");
    btn.disabled = true;
    btn.innerHTML = icon("refresh-cw");

    try {
        const resp = await fetch("/api/wiki/health-check", { method: "POST" });
        if (!resp.ok) throw new Error(resp.statusText);
        const result = await resp.json();

        let msg = "**Wiki 健康检查报告**\n\n";
        const suggestions = result.suggestions || [];

        if (suggestions.length === 0) {
            msg += "一切正常，没有发现问题。\n";
        } else {
            suggestions.forEach((s, i) => {
                if (typeof s === "string") {
                    msg += `${i + 1}. ${s}\n`;
                } else {
                    const icon = { orphan: "🔗", broken_link: "⚠️", contradiction: "❌", missing: "📝", thin: "📄", error: "🔴" }[s.type] || "ℹ️";
                    msg += `${i + 1}. ${icon} **${s.type}**: ${s.description}\n`;
                    if (s.pages && s.pages.length) msg += `   相关: ${s.pages.join(", ")}\n`;
                }
            });
        }

        if (result.stats) {
            const st = result.stats;
            msg += `\n---\n**统计**: ${st.total_pages || 0} 页 | 概念 ${st.concepts || 0} | 实体 ${st.entities || 0}`;
            if (st.cross_links) msg += ` | 交叉链接 ${st.cross_links}`;
        }

        addMessage("assistant", msg);
    } catch (err) {
        addMessage("assistant", `健康检查失败: ${err.message}`);
    } finally {
        btn.disabled = false;
        btn.innerHTML = icon("activity");
    }
});
