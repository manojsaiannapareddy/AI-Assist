function showToast(message) {
    let container = document.getElementById("toast-container");
    if (!container) {
        container = document.createElement("div");
        container.id = "toast-container";
        document.body.appendChild(container);
    }

    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    container.appendChild(toast);

    requestAnimationFrame(() => toast.classList.add("show"));
    setTimeout(() => {
        toast.classList.remove("show");
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);

    if (params.get("signup") === "success") {
        showToast("Account created — please log in.");
    }
    if (params.get("welcome") === "success") {
        showToast("Signed in successfully.");
    }
    if (params.has("signup") || params.has("welcome")) {
        window.history.replaceState({}, document.title, window.location.pathname);
    }
});