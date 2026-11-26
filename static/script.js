const chatBox = document.getElementById("chat-box");
const promptInput = document.getElementById("prompt");
const sendButton = document.getElementById("send-btn");
const newChatButton = document.getElementById("new-chat-btn");
const sessionListContainer = document.getElementById("session-list");
const chatTitle = document.getElementById("chat-title");
const headerSub = document.getElementById("header-sub");
const botPicker = document.getElementById("bot-picker");

let currentSessionId = null;

function handleAuthFailure(response) {
    if (response.status === 401) {
        window.location = "/login";
        return true;
    }
    return false;
}

async function loadChatbots() {
    try {
        const response = await fetch("/api/chatbots");
        if (handleAuthFailure(response)) return;
        const bots = await response.json();

        botPicker.innerHTML = "";
        if (bots.length === 0) {
            const opt = document.createElement("option");
            opt.textContent = "No assistants assigned";
            opt.disabled = true;
            botPicker.appendChild(opt);
            botPicker.setAttribute("disabled", "");
            newChatButton.setAttribute("disabled", "");
            return;
        }
        bots.forEach(bot => {
            const opt = document.createElement("option");
            opt.value = bot.bot_key;
            opt.textContent = bot.name;
            opt.title = bot.description || "";
            botPicker.appendChild(opt);
        });
    } catch (err) {
        console.error("Could not load assistant list:", err);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    loadChatbots().then(loadSessions);
});

newChatButton.addEventListener("click", createNewSession);
sendButton.addEventListener("click", sendPrompt);
promptInput.addEventListener("keypress", (e) => {
    if (e.key === "Enter") sendPrompt();
});

async function loadSessions() {
    try {
        const response = await fetch('/api/sessions');
        if (handleAuthFailure(response)) return;
        const sessions = await response.json();
        
        sessionListContainer.innerHTML = "";
        
        sessions.forEach(session => {
            const div = document.createElement("div");
            div.classList.add("session-item");
            if(session.id === currentSessionId) div.classList.add("active");
            const titleEl = document.createElement("span");
            titleEl.textContent = session.title;
            div.appendChild(titleEl);
            const botEl = document.createElement("span");
            botEl.classList.add("session-bot");
            botEl.textContent = session.bot_name || "AI-Assist";
            div.appendChild(botEl);
            div.onclick = () => selectSession(session.id, session.title, session.bot_name);
            sessionListContainer.appendChild(div);
        });

        if (sessions.length > 0 && !currentSessionId) {
            selectSession(sessions[0].id, sessions[0].title, sessions[0].bot_name);
        }
    } catch (err) {
        console.error("Failed loading chat list:", err);
    }
}

async function createNewSession() {
    try {
        const response = await fetch('/api/sessions/new', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ bot_key: botPicker.value })
        });
        if (handleAuthFailure(response)) return;
        const newSession = await response.json();
        if (!response.ok) {
            showToast(newSession.error || "Could not start that chat");
            return;
        }

        currentSessionId = newSession.id;
        await loadSessions();
        selectSession(newSession.id, newSession.title, newSession.bot_name);
        showToast("New chat with " + newSession.bot_name);               
    } catch (err) {
        console.error("Could not build a clean session framework:", err);
    }
}

async function selectSession(sessionId, title, botName) {
    currentSessionId = sessionId;
    chatTitle.textContent = title;
    if (headerSub) {
        headerSub.textContent = (botName || "AI-Assist") + " · Factory Operations";
    }
    currentSessionId = sessionId;
    chatTitle.textContent = title;
    promptInput.removeAttribute("disabled");
    sendButton.removeAttribute("disabled");

    document.querySelectorAll(".session-item").forEach(el => el.classList.remove("active"));
    loadSessions(); 

    chatBox.innerHTML = '<div class="ai-message">Loading message history...</div>';

    try {
        const response = await fetch(`/api/sessions/${sessionId}/messages`);
        if (handleAuthFailure(response)) return;
        const messages = await response.json();
        
        chatBox.innerHTML = "";
        
        if(messages.length === 0) {
            chatBox.innerHTML = '<div class="ai-message">This is a brand new chat. Ask me anything!</div>';
        } else {
            messages.forEach(msg => {
                const className = msg.sender === 'user' ? 'user-message' : 'ai-message';
                addMessage(msg.message_text, className);
            });
        }
    } catch (err) {
        chatBox.innerHTML = '<div class="ai-message">Error loading chat contents.</div>';
    }
}

function addMessage(text, className) {
    const message = document.createElement("div");
    message.classList.add(className);
    message.textContent = text;
    message.style.cursor = "pointer";
    message.title = "Click to copy";
    message.addEventListener("click", () => {
        const content = message.textContent;
        navigator.clipboard.writeText(content)
            .then(() => showToast("Copied to clipboard"))
            .catch(() => showToast("Copy failed"));
    });

    chatBox.appendChild(message);
    chatBox.scrollTop = chatBox.scrollHeight;
    return message;
}

async function sendPrompt() {
    const prompt = promptInput.value.trim();
    if (!prompt || !currentSessionId) return;

    addMessage(prompt, "user-message");
    promptInput.value = "";

    const aiMessage = addMessage("", "ai-message");
    aiMessage.innerHTML = '<span class="typing"><span></span><span></span><span></span></span>';

    try {
        const response = await fetch("/api/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ prompt: prompt, session_id: currentSessionId })
        });
        if (handleAuthFailure(response)) return;
        if (response.status === 403) {
            const err = await response.json();
            aiMessage.textContent = err.error || "This assistant is no longer available to your role.";
            await loadChatbots();
            return;
        }
        if (!response.ok || !response.body) throw new Error("Server communication fault");

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let full = "";

        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            full += decoder.decode(value, { stream: true });
            if (full) aiMessage.textContent = full;   // replaces the dots on first real text
            chatBox.scrollTop = chatBox.scrollHeight;
        }

        loadSessions();
    } catch (error) {
        aiMessage.textContent = "Error: Could not retrieve response.";
    }
}