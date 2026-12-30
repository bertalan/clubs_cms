/**
 * The hero slider (website/blocks/hero_slider_block.html): arrows, dots, autoplay.
 *
 * The page loads it as a module, so it runs once also with more than one slider, and
 * each slider works on its own. Without it the first slide stays, with no controls.
 */

// Under a second it is a mistake in the panel, and a page that flashes.
const SHORTEST = 1000;
const lessMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

function start(slider) {
  const list = slider.querySelector('.block-hero-slider__slides');
  const slides = Array.from(list.children);
  const dots = Array.from(slider.querySelectorAll('.block-hero-slider__dot'));
  const controls = slider.querySelector('.block-hero-slider__controls');
  const pause = slider.querySelector('.block-hero-slider__pause');
  const interval = Math.max(Number(slider.dataset.interval) || 0, SHORTEST);

  let current = 0;
  let playing = slider.dataset.autoplay === 'true';
  // The person is reading or using the slider: it waits.
  let pointerInside = false;
  let focusInside = false;
  let timer;

  function show(number) {
    current = (number + slides.length) % slides.length;
    slides.forEach((slide, index) => {
      slide.classList.toggle('active', index === current);
      slide.toggleAttribute('inert', index !== current);
    });
    dots.forEach((dot, index) => {
      dot.classList.toggle('active', index === current);
      if (index === current) dot.setAttribute('aria-current', 'true');
      else dot.removeAttribute('aria-current');
    });
  }

  function update() {
    const moving = playing && !lessMotion.matches && !pointerInside && !focusInside;
    clearTimeout(timer);
    if (moving) {
      timer = setTimeout(() => { show(current + 1); update(); }, interval);
    }
    // Only a slide that the person asked for is read out.
    list.setAttribute('aria-live', moving ? 'off' : 'polite');
    if (pause) {
      pause.hidden = lessMotion.matches;
      pause.classList.toggle('block-hero-slider__pause--paused', !playing);
      pause.setAttribute('aria-label', playing ? pause.dataset.pause : pause.dataset.play);
    }
  }

  slider.querySelectorAll('.block-hero-slider__arrow').forEach((arrow) => {
    arrow.addEventListener('click', () => {
      show(current + (arrow.dataset.direction === 'prev' ? -1 : 1));
      update();
    });
  });

  dots.forEach((dot, index) => {
    dot.addEventListener('click', () => { show(index); update(); });
  });

  if (pause) {
    pause.addEventListener('click', () => {
      playing = !playing;
      // Who asks for it wants to see it move, with the pointer or the focus still here.
      if (playing) pointerInside = focusInside = false;
      update();
    });
  }

  slider.addEventListener('pointerenter', () => { pointerInside = true; update(); });
  slider.addEventListener('pointerleave', () => { pointerInside = false; update(); });
  slider.addEventListener('focusin', () => { focusInside = true; update(); });
  slider.addEventListener('focusout', (event) => {
    focusInside = slider.contains(event.relatedTarget);
    update();
  });
  lessMotion.addEventListener('change', update);

  slider.querySelectorAll('.block-hero-slider__controls, .block-hero-slider__arrows')
    .forEach((part) => { part.hidden = false; });
  // Many dots go on more lines: the text of the slides stays above them.
  new ResizeObserver(() => {
    slider.style.setProperty('--slider-controls', `${controls.offsetHeight}px`);
  }).observe(controls);
  update();
}

document.querySelectorAll('.block-hero-slider[data-interval]').forEach(start);
