const chatMessages = document.getElementById("chat-messages");
const memoryList = document.getElementById("memory-list");
const inputEl = document.getElementById("msg");
const sendBtn = document.getElementById("sendBtn");
const memorySearch = document.getElementById("memorySearch");
const newChatBtn = document.getElementById("newChatBtn");
const clearMemoryBtn = document.getElementById("clearMemoryBtn");
const toggleModeBtn = document.getElementById("toggleMode");
const colorCycleBtn = document.getElementById("colorCycle");

const colors = ["#101828", "#1d4ed8", "#c2410c", "#0f766e"];
let colorIndex = 0;
let userId = localStorage.getItem("user_id") || `user_${Date.now()}`;
let conversations = [];
let activeConversationId = localStorage.getItem("active_conversation_id");
activeConversationId = activeConversationId ? Number(activeConversationId) : null;

localStorage.setItem("user_id", userId);

const hasArabic = text => /[\u0600-\u06FF]/.test(text);

const escapeHtml = text => {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
};

const addMessage = (text, className) => {
    const msgDiv = document.createElement("div");
    msgDiv.className = `message ${className}`;
    msgDiv.innerText = text;
    msgDiv.dir = hasArabic(text) ? "rtl" : "ltr";
    chatMessages.appendChild(msgDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;
};

const renderTranscript = conversation => {
    chatMessages.innerHTML = "";

    if (!conversation || !conversation.turns.length) {
        return;
    }

    conversation.turns.forEach(turn => {
        const className = turn.role === "user" ? "user-msg" : "bot-msg";
        addMessage(turn.text, className);
    });
    chatMessages.scrollTop = chatMessages.scrollHeight;
};

const parseConversation = memory => {
    const userLines = (memory.input || "")
        .split("\n")
        .map(line => line.trim())
        .filter(Boolean);

    const botLines = (memory.diagnosis || "")
        .split("\n")
        .map(line => line.trim())
        .filter(Boolean);

    const turns = [];
    const maxLength = Math.max(userLines.length, botLines.length);

    for (let index = 0; index < maxLength; index += 1) {
        if (userLines[index]) {
            turns.push({
                role: "user",
                text: userLines[index].replace(/^User:\s*/i, ""),
            });
        }

        if (botLines[index]) {
            turns.push({
                role: "bot",
                text: botLines[index].replace(/^Bot:\s*/i, ""),
            });
        }
    }

    const titleSource = turns.find(turn => turn.role === "user")?.text || "New conversation";

    return {
        id: memory.id,
        title: titleSource.length > 34 ? `${titleSource.slice(0, 34)}...` : titleSource,
        fullTitle: titleSource,
        timestamp: memory.timestamp,
        turns,
    };
};

const renderConversationList = items => {
    memoryList.innerHTML = "";

    if (!items.length) {
        memoryList.innerHTML = `<div class="memory-empty">No conversations yet.</div>`;
        return;
    }

    items.forEach(conversation => {
        const button = document.createElement("button");
        button.className = "memory-item";

        if (conversation.id === activeConversationId) {
            button.classList.add("active");
        }

        const lastTurn = conversation.turns[conversation.turns.length - 1]?.text || "";
        const preview = lastTurn.length > 50 ? `${lastTurn.slice(0, 50)}...` : lastTurn;

        button.innerHTML = `
            <span class="memory-title">${escapeHtml(conversation.title)}</span>
            <span class="memory-preview">${escapeHtml(preview)}</span>
        `;

        button.onclick = () => {
            activeConversationId = conversation.id;
            localStorage.setItem("active_conversation_id", String(activeConversationId));
            renderConversationList(filterConversations(memorySearch.value));
            renderTranscript(conversation);
        };

        memoryList.appendChild(button);
    });
};

const filterConversations = searchValue => {
    const normalizedSearch = searchValue.trim().toLowerCase();
    if (!normalizedSearch) {
        return conversations;
    }

    return conversations.filter(conversation => {
        const text = `${conversation.fullTitle} ${conversation.turns.map(turn => turn.text).join(" ")}`.toLowerCase();
        return text.includes(normalizedSearch);
    });
};

const loadMemoryList = () => {
    fetch(`/memories?user_id=${encodeURIComponent(userId)}`)
        .then(res => res.json())
        .then(data => {
            conversations = data.map(parseConversation);

            if (!activeConversationId && conversations.length) {
                activeConversationId = conversations[0].id;
                localStorage.setItem("active_conversation_id", String(activeConversationId));
            }

            const visibleConversations = filterConversations(memorySearch.value);
            renderConversationList(visibleConversations);

            const activeConversation = conversations.find(conversation => conversation.id === activeConversationId);
            if (activeConversation) {
                renderTranscript(activeConversation);
            } else if (conversations.length) {
                activeConversationId = conversations[0].id;
                localStorage.setItem("active_conversation_id", String(activeConversationId));
                renderConversationList(visibleConversations);
                renderTranscript(conversations[0]);
            }
        })
        .catch(() => {
            memoryList.innerHTML = `<div class="memory-empty">Failed to load conversations.</div>`;
        });
};

const startNewChat = () => {
    fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            message: "reset",
            user_id: userId,
        }),
    })
        .finally(() => {
            activeConversationId = null;
            localStorage.removeItem("active_conversation_id");
            chatMessages.innerHTML = "";
            inputEl.value = "";
            inputEl.focus();
            loadMemoryList();
        });
};

const clearMemory = () => {
    fetch("/memories/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId }),
    })
        .then(res => res.json())
        .then(data => {
            activeConversationId = null;
            localStorage.removeItem("active_conversation_id");
            conversations = [];
            chatMessages.innerHTML = "";
            alert(data.message);
            loadMemoryList();
        })
        .catch(() => alert("Failed to clear memory."));
};

const send = () => {
    const message = inputEl.value.trim();
    if (!message) return;

    addMessage(message, "user-msg");
    inputEl.value = "";

    const typingDiv = document.createElement("div");
    typingDiv.className = "message bot-msg typing";
    typingDiv.innerText = "Bot is analyzing...";
    chatMessages.appendChild(typingDiv);
    chatMessages.scrollTop = chatMessages.scrollHeight;

    fetch("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            message,
            user_id: userId,
            conversation_id: activeConversationId,
        }),
    })
        .then(res => res.json())
        .then(data => {
            typingDiv.remove();
            if (data.conversation_id) {
                activeConversationId = Number(data.conversation_id);
                localStorage.setItem("active_conversation_id", String(activeConversationId));
            }
            addMessage(data.response, "bot-msg");
            loadMemoryList();
        })
        .catch(() => {
            typingDiv.remove();
            addMessage("Something went wrong. Please try again.", "bot-msg");
        });
};

window.onload = () => {
    const mode = localStorage.getItem("mode") || "light";
    document.body.classList.add(mode);

    const savedColor = localStorage.getItem("botColor") || colors[0];
    document.documentElement.style.setProperty("--bot-color", savedColor);
    colorIndex = Math.max(colors.indexOf(savedColor), 0);

    loadMemoryList();
};

inputEl.addEventListener("input", () => {
    inputEl.dir = hasArabic(inputEl.value) ? "rtl" : "ltr";
});

inputEl.addEventListener("keypress", event => {
    if (event.key === "Enter") {
        event.preventDefault();
        send();
    }
});

memorySearch.addEventListener("input", () => {
    renderConversationList(filterConversations(memorySearch.value));
});

clearMemoryBtn.addEventListener("click", clearMemory);
newChatBtn.addEventListener("click", startNewChat);
sendBtn.addEventListener("click", send);

toggleModeBtn.onclick = () => {
    document.body.classList.toggle("dark");
    document.body.classList.toggle("light");
    const mode = document.body.classList.contains("dark") ? "dark" : "light";
    localStorage.setItem("mode", mode);
};

colorCycleBtn.onclick = () => {
    colorIndex = (colorIndex + 1) % colors.length;
    document.documentElement.style.setProperty("--bot-color", colors[colorIndex]);
    localStorage.setItem("botColor", colors[colorIndex]);
};
