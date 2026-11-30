const form = document.getElementById('login-form');
const userField = document.getElementById('login-username');
const pwField = document.getElementById('login-password');
const alertBox = document.getElementById('login-alert');
const submitBtn = document.getElementById('login-submit');
const nextTarget = document.body.dataset.next || '/admin';

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  alertBox.hidden = true;
  alertBox.textContent = '';
  submitBtn.disabled = true;

  try {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify({
        username: userField.value.trim(),
        password: pwField.value,
        next: nextTarget,
      }),
    });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) {
      alertBox.textContent = payload.detail || '로그인에 실패했습니다.';
      alertBox.hidden = false;
      pwField.value = '';
      pwField.focus();
      return;
    }
    window.location.assign(payload.redirect_to || nextTarget);
  } catch (_) {
    alertBox.textContent = '네트워크 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.';
    alertBox.hidden = false;
  } finally {
    submitBtn.disabled = false;
  }
});
