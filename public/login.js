"use strict";

const form = document.getElementById("login");
const fields = document.getElementById("fields");
const username = document.getElementById("username");
const password = document.getElementById("password");
const code = document.getElementById("code");
const submit = document.getElementById("submit");
const message = document.getElementById("message");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;

  submit.disabled = true;
  submit.textContent = "Signing in…";
  message.textContent = "";
  let signedIn = false;

  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: username.value, password: password.value, code: code.value }),
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
    });

    code.value = "";
    if (response.status === 204) {
      password.value = "";
      location.replace("/" + location.hash);
      signedIn = true;
    } else if (response.status === 401) {
      password.value = "";
      message.textContent = code.required
        ? "The username, password, or authenticator code was incorrect."
        : "The username or password was incorrect.";
      password.focus();
    } else if (response.status === 429) {
      message.textContent = "Too many sign-in attempts. Wait a moment before trying again.";
    } else {
      message.textContent = "Sign-in is unavailable right now. Try again shortly.";
    }
  } catch {
    message.textContent = "Could not connect to ServerByte. Try again shortly.";
  } finally {
    if (!signedIn) {
      submit.disabled = false;
      submit.textContent = "Sign in";
    }
  }
});

async function loadLoginOptions() {
  try {
    const response = await fetch("/api/login/options", {
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
    });
    if (!response.ok) throw new Error("Login options unavailable");
    const options = await response.json();
    code.required = options.totp === true;
    document.getElementById("code-row").hidden = !code.required;
    fields.disabled = false;
  } catch {
    message.textContent = "Could not load sign-in. Reload the page to try again.";
  }
}

loadLoginOptions();
