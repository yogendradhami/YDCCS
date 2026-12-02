document.addEventListener("click", (event) => {
    if (!(event.target instanceof Element)) {
        return;
    }

    const button = event.target.closest("[data-password-toggle]");
    if (!(button instanceof HTMLButtonElement)) {
        return;
    }

    const inputId = button.getAttribute("aria-controls");
    const input = inputId ? document.getElementById(inputId) : null;
    if (!(input instanceof HTMLInputElement)) {
        return;
    }

    const showPassword = input.type === "password";
    input.type = showPassword ? "text" : "password";
    button.setAttribute("aria-pressed", String(showPassword));
    button.setAttribute(
        "aria-label",
        showPassword ? "Hide password" : "Show password",
    );
    button.classList.toggle("is-visible", showPassword);
});
