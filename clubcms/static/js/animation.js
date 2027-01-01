/**
 * Animated pictures (templates/includes/animation_button.html).
 *
 * The page has the first picture, still. This script puts the moving version in its place,
 * and shows the button that stops it and starts it again (WCAG 2.2.2). Without the script
 * nothing moves. Who asked the device for less motion, or for less data, starts it by hand.
 */

const lessMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

/** Make the button work on the picture, and start it. Return the function that stops it. */
export function animate(image, button) {
  const { animation, stop, start } = button.dataset;
  const { src, srcset } = image;
  let moving;

  function say(now) {
    moving = now;
    button.classList.toggle('block-hero-slider__pause--paused', !moving);
    button.setAttribute('aria-label', moving ? stop : start);
  }

  async function play() {
    say(true);
    // The still picture stays until the other is here: it can weigh some megabytes.
    const arriving = new Image();
    arriving.src = animation;
    try {
      await arriving.decode();
    } catch {
      say(false); // the button tries again
      return;
    }
    if (!moving) return;
    image.removeAttribute('srcset');
    image.src = animation;
  }

  function pause() {
    seen.disconnect();
    if (!moving) return;
    say(false);
    if (srcset) image.srcset = srcset;
    image.src = src;
  }

  // Nothing is loaded before the picture is on the screen.
  const seen = new IntersectionObserver((entries) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    seen.disconnect();
    if (!moving) play();
  });

  button.addEventListener('click', () => (moving ? pause() : play()));
  say(false);
  button.hidden = false;
  if (!lessMotion.matches && !navigator.connection?.saveData) seen.observe(image);
  return pause;
}

document.querySelectorAll('.animation__button').forEach((button) => {
  animate(button.parentElement.querySelector('img'), button);
});
