/**
 * Says that the chosen files are too large together before the browser sends them
 * (website/uploads/upload_photo.html). Without this script the web server refuses the
 * request after the wait, on a page of its own that does not say what to do.
 *
 * The limit and the message come from PhotoUploadForm. The browser shows the message at
 * the field, reads it to screen readers, and does not send the form.
 */
document.querySelectorAll('input[type="file"][data-max-bytes]').forEach((input) => {
  function check() {
    const size = Array.from(input.files).reduce((total, file) => total + file.size, 0);
    const isTooLarge = size > Number(input.dataset.maxBytes);
    input.setCustomValidity(isTooLarge ? input.dataset.tooLarge : '');
    return isTooLarge;
  }

  input.addEventListener('change', () => {
    if (check()) input.reportValidity();
  });
  check(); // the way back to this page can bring the chosen files back
});
