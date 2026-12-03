function clearLocationFragment() {
  window.history.replaceState(
    null,
    document.title,
    window.location.pathname + window.location.search,
  );
}

function initializeAccessCodeForm() {
  const form = document.querySelector("[data-fragment-access-form]");
  const input = form && form.querySelector("[data-fragment-access-input]");
  const token = window.location.hash.slice(1);

  if (form && input && token) {
    input.value = token;
    clearLocationFragment();
    form.requestSubmit();
  }
}

function initializeInvitationForms() {
  const fragment = window.location.hash.slice(1);
  const forms = document.querySelectorAll("[data-fragment-token-form]");

  forms.forEach((form) => {
    const input = form.querySelector("[data-fragment-token-input]");
    const storageKey = `invitation-token:${form.dataset.fragmentTokenForm}`;

    if (!input) {
      return;
    }

    if (fragment) {
      sessionStorage.setItem(storageKey, fragment);
      clearLocationFragment();
    }

    if (!input.value) {
      input.value = sessionStorage.getItem(storageKey) || "";
    }

    form.addEventListener("submit", () => {
      sessionStorage.removeItem(storageKey);
    });
  });
}

initializeInvitationForms();
initializeAccessCodeForm();
