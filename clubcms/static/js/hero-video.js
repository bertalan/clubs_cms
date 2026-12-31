/**
 * The pause button of a hero video (website/blocks/hero_video_block.html).
 *
 * The video starts by itself and goes round, so there is a way to stop it (WCAG 2.2.2).
 * The button appears with the video: one of another site arrives after a click, see
 * on-click.js. Who asked the device for less motion starts it by hand.
 */

const lessMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

function start(hero) {
  const button = hero.querySelector('.block-hero-video__pause');
  const video = () => hero.querySelector('video');

  function update() {
    const { paused } = video();
    button.hidden = false;
    button.classList.toggle('block-hero-slider__pause--paused', paused);
    button.setAttribute('aria-label', paused ? button.dataset.play : button.dataset.pause);
    // The click that opened the video leaves the focus on it, and it is only a decoration.
    if (document.activeElement === video()) button.focus({ preventScroll: true });
  }

  button.addEventListener('click', () => {
    if (video().paused) video().play().catch(update);
    else video().pause();
  });

  // The events of a video do not go up the page: here they are heard on their way down.
  ['loadeddata', 'play', 'pause'].forEach((name) => hero.addEventListener(name, update, true));

  const first = video();
  if (!first) return;
  if (lessMotion.matches) {
    first.autoplay = false;
    first.pause();
  }
  if (first.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) update();
}

document.querySelectorAll('.block-hero-video').forEach(start);
