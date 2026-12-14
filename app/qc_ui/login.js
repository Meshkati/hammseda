const form = document.querySelector("form");
const error = form.querySelector("[role=alert]");
const submit = form.querySelector("button");
form.onsubmit = async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  submit.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/qc/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-QC": "1" },
      body: JSON.stringify({
        username: form.querySelector("#username").value.trim(),
        password: form.querySelector("#password").value,
      }),
    });
    if (response.ok) {
      location.replace("/qc");
      return;
    }
    error.textContent = response.status === 429
      ? "تلاش‌های زیادی برای ورود انجام شده. کمی بعد دوباره امتحان کن."
      : "ورود انجام نشد. نام کاربری و رمز رو بررسی کن.";
  } catch {
    error.textContent = "ارتباط با سرور برقرار نشد.";
  }
  error.hidden = false;
  submit.disabled = false;
};
