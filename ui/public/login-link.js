/*
 * Chainlit's sign-in page has no slot for a sign-up link, so this adds one under
 * the form, and a note after a new account is created. It does nothing on any
 * other page. The sign-up page itself is served by ui/accounts.py.
 */
(function () {
  function decorateLogin() {
    if (location.pathname !== "/login" || document.getElementById("account-links")) return;
    var form = document.querySelector("form");
    if (!form) return;

    var box = document.createElement("div");
    box.id = "account-links";
    if (new URLSearchParams(location.search).has("created")) {
      var note = document.createElement("p");
      note.className = "account-note";
      note.setAttribute("role", "status");
      note.textContent = "Account created. Sign in with it below.";
      box.appendChild(note);
    }
    var prompt = document.createElement("p");
    prompt.appendChild(document.createTextNode("No account yet? "));
    var link = document.createElement("a");
    link.href = "/register";
    link.textContent = "Create one";
    prompt.appendChild(link);
    box.appendChild(prompt);
    form.insertAdjacentElement("afterend", box);
  }

  new MutationObserver(decorateLogin).observe(document.documentElement, { childList: true, subtree: true });
  decorateLogin();
})();
