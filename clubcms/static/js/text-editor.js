/**
 * The small text editor of the forms where members write. No library. Its markup and its
 * words are in templates/account/includes/text_editor.html.
 *
 * The textarea stays in the form and is what the site receives. The editor hides it, writes
 * in it the text as HTML made only of the elements below, and says so with the field
 * "body_format". If this file does not start, the textarea works as it always did.
 *
 * Text from outside, pasted or back from a form with an error, never enters the page as it
 * is: it is read in a document of its own and written again. That is for the person who
 * writes. The site trusts none of it, and cleans what it receives.
 */

const HEADING = /^H[1-6]$/;
const LIST = /^[OU]L$/;
const BLOCK = /^(ADDRESS|ARTICLE|ASIDE|BLOCKQUOTE|CAPTION|CENTER|D[DLT]|DETAILS|DIALOG|DIV|FIELDSET|FIGCAPTION|FIGURE|FOOTER|FORM|H[1-6R]|HEADER|LEGEND|LI|MAIN|NAV|[OU]L|P|PRE|SECTION|SUMMARY|TABLE|TR)$/;
const LEFT_OUT = /^(AUDIO|BUTTON|CANVAS|HEAD|IFRAME|MATH|NOSCRIPT|OBJECT|SCRIPT|SELECT|STYLE|SVG|TEMPLATE|TEXTAREA|VIDEO)$/i;

const SIGN = '\ue000'; // no text has it
const FIREFOX = CSS.supports('-moz-appearance', 'none');
// The engine of Apple, so also the other browsers of an iPhone
const SAFARI = CSS.supports('font', '-apple-system-body');

const MAC = /Mac|iP(hone|ad|od)/.test(navigator.platform);

// ---- A text as blocks: { tag: 'p', 'h3', 'ul' or 'ol', runs: [{ text, bold, italic, href }] }

/** The address of a web page, or nothing. The site refuses a link with a backslash. */
function webAddress(text) {
  try {
    const url = new URL(text.trim());
    return /^https?:$/.test(url.protocol) ? url.href.replaceAll('\\', '%5C') : '';
  } catch {
    return '';
  }
}

/** Word writes a list as paragraphs, with the bullet or the number as text. */
function wordList(node) {
  if (!/mso-list:\s*l\d/i.test(node.getAttribute('style'))) return '';
  const mark = node.querySelector('[style*="mso-list:Ignore" i]');
  return mark && /^\s*\w+[.)]/.test(mark.textContent) ? 'ol' : 'ul';
}

function formatOf(node, format) {
  const name = node.nodeName;
  const weight = { normal: 400, bold: 700, bolder: 700 }[node.style.fontWeight] || Number(node.style.fontWeight);
  const slant = node.style.fontStyle;
  const space = node.style.whiteSpace;
  return {
    bold: weight ? weight >= 600 : format.bold || /^(B|STRONG)$/.test(name),
    italic: slant ? slant !== 'normal' : format.italic || /^(I|EM)$/.test(name),
    href: name === 'A' ? webAddress(node.getAttribute('href') || '') : format.href,
    heading: format.heading || HEADING.test(name),
    // A list inside a list becomes part of it. Chrome can leave an item outside its list.
    list: format.list || (LIST.test(name) ? name.toLowerCase() : name === 'LI' ? 'ul' : wordList(node)),
    inItem: format.inItem || name === 'LI',
    // In the editor, as in <pre>, the end of a line in the text is the end of a line
    lines: space ? /^(pre|break)/.test(space) : format.lines || name === 'PRE',
  };
}

const hasBlock = (node, kind) => kind.test(node.nodeName) || [...node.childNodes].some((child) => hasBlock(child, kind));

/**
 * The blocks of `root`. `lines`: the end of a line in the text is the end of a line. `exact`: all
 * the spaces stay, also those that somebody has just written at the end.
 */
function read(root, lines, exact) {
  const blocks = [];
  let block = null;
  let newLine = false; // before the next words of the same block

  function add(text, format) {
    if (!exact) {
      text = text.replace(/[\u200b\ufeff]/g, '').replace(format.lines ? /[ \t\r\f]+/g : /[ \t\r\n\f]+/g, ' ');
      if (!block || newLine) text = text.trimStart();
    }
    if (!text) return;
    if (!block) blocks.push(block = { tag: format.list || (format.heading ? 'h3' : 'p'), runs: [] });
    else if (newLine) {
      newLine = false;
      endLine(format);
    }
    const last = block.runs.at(-1);
    if (!exact && /[ \n]$/.test(last?.text)) text = text.replace(/^ /, '');
    const bold = format.bold && block.tag !== 'h3'; // a heading is bold by itself
    if (last && last.bold === bold && last.italic === format.italic && last.href === format.href) last.text += text;
    else if (text) block.runs.push({ text, bold, italic: format.italic, href: format.href });
  }

  /** The panel of the staff loses the end of a line that is inside a link. */
  const endLine = (format) => add('\n', { ...format, href: '', lines: true });

  function addText(text, format) {
    if (!format.lines) return add(text, format);
    text.split('\n').forEach((line, number) => {
      if (number) endLine(format);
      add(line, format);
    });
  }

  function visit(node, format) {
    if (node.nodeType === Node.TEXT_NODE) return addText(node.data, format);
    // Safari writes so, in what it pastes, a simple space beside a format
    if (node.className === 'Apple-converted-space') return addText(node.textContent.replaceAll('\u00a0', ' '), format);
    if (node.nodeName === 'BR') return endLine(format);
    if (!node.style || LEFT_OUT.test(node.nodeName)) return;
    if (/mso-list:\s*ignore/i.test(node.getAttribute('style'))) return;
    const isBlock = BLOCK.test(node.nodeName);
    // A paragraph in an item of a list is a line of it
    const split = () => {
      if (!isBlock) return;
      if (format.inItem && !LIST.test(node.nodeName) && node.nodeName !== 'LI') newLine = Boolean(block);
      else { block = null; newLine = false; }
    };
    split();
    for (const child of node.childNodes) visit(child, formatOf(node, format));
    if (/^T[DH]$/.test(node.nodeName)) add(' ', format);
    split();
  }

  // `exact` reads one block: a paragraph in it is a line of it, also without its <li>
  const plain = { bold: false, italic: false, href: '', heading: false, list: '', inItem: Boolean(exact), lines };
  for (const child of root.childNodes) visit(child, plain);
  if (exact) return blocks;
  for (const { runs } of blocks) {
    while (runs.length && !(runs.at(-1).text = runs.at(-1).text.trimEnd())) runs.pop();
  }
  return blocks.filter(({ runs }) => runs.length);
}

/** Outside the page nothing in it runs or loads. */
const parse = (html) => new DOMParser().parseFromString(html, 'text/html').body;

/** As the site does with a plain text: a blank line between two paragraphs. */
function readPlain(text) {
  const paragraph = document.createElement('p');
  return text.replace(/\r\n?/g, '\n').split(/\n{2,}/).flatMap((part) => {
    paragraph.textContent = part;
    return read({ childNodes: [paragraph] }, true);
  });
}

const escaped = (text) => text.replace(/[&<>"]/g, (sign) => `&#${sign.charCodeAt(0)};`);

function writeRuns(runs) {
  let html = '';
  let open = '';
  for (const { text, bold, italic, href } of runs) {
    if (href !== open) {
      html += (open && '</a>') + (href && `<a href="${escaped(href)}">`);
      open = href;
    }
    let part = escaped(text).replaceAll('\n', '<br>');
    if (italic) part = `<i>${part}</i>`;
    if (bold) part = `<b>${part}</b>`;
    html += part;
  }
  return html + (open && '</a>');
}

function write(blocks) {
  let html = '';
  let open = '';
  for (const { tag, runs } of blocks) {
    const list = tag === 'ul' || tag === 'ol' ? tag : '';
    if (list !== open) {
      html += (open && `</${open}>`) + (list && `<${list}>`);
      open = list;
    }
    html += `<${list ? 'li' : tag}>${writeRuns(runs) || '<br>'}</${list ? 'li' : tag}>`;
  }
  return html + (open && `</${open}>`);
}

// ---- The editor

/**
 * What changes the text goes through here. document.execCommand is old, but it is the only
 * way that works in every browser and that Ctrl+Z can take back.
 */
const command = (name, value) => document.execCommand(name, false, value);

function start(template) {
  const textarea = document.getElementById(template.dataset.textEditor);
  const mark = textarea.form.elements.body_format;
  const label = textarea.labels[0];
  const editor = template.content.firstElementChild.cloneNode(true);
  const bar = editor.querySelector('[role=toolbar]');
  const buttons = [...bar.querySelectorAll('button')];
  const area = editor.querySelector('[role=textbox]');
  const panel = editor.querySelector('.text-editor__link');
  const address = panel.querySelector('input');
  const problem = panel.querySelector('[role=alert]');
  const linkButton = bar.querySelector('[data-format=link]');
  let kept = null; // the last selection in the text

  let sent = ''; // what the editor last wrote in the textarea
  let pause = 0; // runs while the textarea does not have the last letters yet

  /** From the textarea to the editor. */
  function fill(text = textarea.value) {
    const blocks = mark.value === 'html' ? read(parse(text), false) : readPlain(text);
    area.replaceChildren(...parse(write(blocks) || '<p><br></p>').childNodes);
  }

  /** From the editor to the textarea. */
  function sync() {
    clearTimeout(pause);
    pause = 0;
    sent = write(read(area, true)).replaceAll(SIGN, '');
    textarea.value = sent;
  }

  /** The element of this kind where the selection starts. */
  function inside(selector) {
    if (!kept) return null;
    const { startContainer: node, startOffset } = kept;
    const at = node.nodeType === Node.TEXT_NODE ? node.parentElement : node.childNodes[startOffset] || node;
    // After an undo Safari can leave the selection outside every element
    const found = (at?.closest ? at : at?.parentElement)?.closest(selector);
    return found && area.contains(found) ? found : null;
  }

  const linkInside = () => [...area.querySelectorAll('a')].find((link) => kept?.intersectsNode(link));

  // ---- The blocks of the text. Each has its `tag`, its `nodes` in the editor and its `runs`

  function blocksNow() {
    const blocks = [];
    let isLoose = false; // text beside a block, and not in one
    // A text that is pasted in a subheading or in an item can be inside it with its own blocks
    const visit = (node, tag, list) => {
      const isBlock = BLOCK.test(node.nodeName);
      const isList = LIST.test(node.nodeName);
      const inner = list && !isList ? LIST : BLOCK; // the paragraphs of an item are its lines
      if (HEADING.test(node.nodeName)) tag = 'h3';
      if (isList) list = node.localName;
      if (isBlock) isLoose = false;
      if (isList || [...node.childNodes].some((child) => hasBlock(child, inner))) {
        node.childNodes.forEach((child) => visit(child, tag, list));
        isLoose = false;
      } else if (isLoose) blocks.at(-1).nodes.push(node);
      else {
        blocks.push({ tag: list || tag, nodes: [node] });
        isLoose = !isBlock;
      }
    };
    area.childNodes.forEach((node) => visit(node, 'p', ''));
    for (const block of blocks) {
      block.runs = read({ childNodes: block.nodes }, true, true).flatMap(({ runs }) => runs);
      // The <br> of an empty line, or after the last one, is not something written
      if (/^\n?$/.test(textOf(block))) block.runs = [];
    }
    return blocks;
  }

  const textOf = ({ runs }) => runs.map(({ text }) => text).join('');
  const stateOf = (blocks) => blocks.map((block) => `${block.tag} ${textOf(block).trimEnd()}`).join('\n\n');
  const isIn = ({ nodes }, node) => nodes.some((own) => own.contains(node));

  /** How many letters of a block come before this place. The end of a line is one of them. */
  function lettersBefore({ nodes }, container, offset) {
    const range = document.createRange();
    range.setStartBefore(nodes[0]);
    range.setEnd(container, offset);
    return range.toString().length + range.cloneContents().querySelectorAll('br').length;
  }

  /** The place after so many letters. Where two pieces meet, a selection starts in the second. */
  function placeAfter({ nodes }, letters, isStart) {
    let place = [nodes[0], 0];
    for (const root of nodes) {
      const pieces = document.createNodeIterator(root);
      for (let node = pieces.nextNode(); node; node = pieces.nextNode()) {
        const isText = node.nodeType === Node.TEXT_NODE;
        if (!isText && node.nodeName !== 'BR') continue;
        const length = isText ? node.length : 1;
        place = isText
          ? [node, Math.min(letters, length)]
          : [node.parentNode, [...node.parentNode.childNodes].indexOf(node)];
        if (letters < length || (isText && !isStart && letters === length)) return place;
        letters -= length;
      }
    }
    return place;
  }

  function selectAgain({ first, from, last, to, collapsed }) {
    const blocks = blocksNow();
    if (!blocks[last]) return;
    const range = document.createRange();
    range.setStart(...placeAfter(blocks[first], from, !collapsed));
    if (!collapsed) range.setEnd(...placeAfter(blocks[last], to));
    select(range);
    remember();
  }

  // For Ctrl+Z: what was selected, for each state of the text that changeBlocks went through
  const selections = new Map();
  const HALFWAY = {};

  /**
   * Gives each block of the selection the tag that `tagOf` says. The browsers have commands for
   * this, but with more blocks, or more lines in one, they move, join and repeat words, each in
   * its own way. Here the blocks are written again, all with one command.
   */
  function changeBlocks(tagOf) {
    const { startContainer, startOffset, endContainer, endOffset, collapsed } = kept;
    const blocks = blocksNow();
    const chosen = blocks.filter((block) => block.nodes.some((node) => kept.intersectsNode(node))
      // A triple click ends at the start of the next block, which is not part of it
      && (collapsed || isIn(block, startContainer) || !isIn(block, endContainer)
        || lettersBefore(block, endContainer, endOffset)));
    if (!chosen.length) return;
    const [start, end] = [chosen[0], chosen.at(-1)];
    const selection = {
      first: blocks.indexOf(start),
      from: isIn(start, startContainer) ? lettersBefore(start, startContainer, startOffset) : 0,
      last: blocks.indexOf(end),
      to: isIn(end, endContainer) ? lettersBefore(end, endContainer, endOffset) : Infinity,
      collapsed,
    };
    selections.set(stateOf(blocks), selection);

    // A list is written again whole
    const outer = (node) => [...area.childNodes].find((child) => child.contains(node));
    let top = outer(start.nodes[0]);
    let bottom = outer(end.nodes.at(-1));
    // A text in no paragraph, just before, would take in the first of the new ones
    const isLoose = (node) => node && !BLOCK.test(node.nodeName);
    while ((top.nodeName !== 'P' || isLoose(top.previousSibling)) && top.previousSibling) top = top.previousSibling;
    // Chrome takes away the empty paragraphs that follow
    while (bottom.nextSibling && !bottom.nextSibling.textContent) bottom = bottom.nextSibling;
    const range = document.createRange();
    range.setStartBefore(top);
    range.setEndAfter(bottom);
    const html = write(blocks.filter(({ nodes }) => range.intersectsNode(nodes[0])).map((block) => {
      const tag = chosen.includes(block) ? tagOf(block.tag) : block.tag;
      return { tag, runs: block.runs.map((run) => ({ ...run, bold: run.bold && tag !== 'h3' })) };
    }));
    const step = (name, value) => {
      select(range);
      command(name, value);
      selections.set(stateOf(blocksNow()), HALFWAY);
    };

    const firstOf = (node) => (LIST.test(node.nodeName) && node.firstChild) || node;
    const lastOf = (node) => (LIST.test(node.nodeName) && node.lastChild) || node;

    // Chrome would put everything in the item, if it is empty
    if (lastOf(bottom) !== bottom && !lastOf(bottom).textContent) {
      range.selectNodeContents(lastOf(bottom));
      step('insertText', SIGN);
    }
    // What takes the place of a list, or of a subheading, would stay inside it. In the place of a
    // paragraph it does not: if there is none before, the change starts from an empty one.
    if (top.nodeName !== 'P') {
      const below = area.childNodes.length - [...area.childNodes].indexOf(bottom);
      range.setStart(firstOf(top), 0);
      range.collapse(true);
      step('insertParagraph');
      range.selectNodeContents(firstOf(area.firstChild));
      if (LIST.test(top.nodeName)) {
        // With a whole list inside a list selected, Safari can stop answering forever
        if (SAFARI) range.collapse(true);
        step(top.localName === 'ol' ? 'insertOrderedList' : 'insertUnorderedList');
      }
      range.selectNodeContents(firstOf(area.firstChild));
      step('formatBlock', '<p>');
      top = area.firstChild;
      bottom = area.childNodes[area.childNodes.length - below];
    }
    range.setStartBefore(top);
    const last = lastOf(bottom);
    range.setEnd(last, last.length ?? last.childNodes.length);
    select(range);
    // With a <br> Chrome would start a new paragraph. Only an empty block needs it, and in the
    // last one Firefox puts it by itself
    let lines = html.replaceAll('<br>', '\n');
    if (FIREFOX) lines = lines.replace(/>\n(?=(<\/\w+>)+$)/, '>');
    command('insertHTML', lines.replace(/(<(p|h3|li)>)\n(?=<\/)/g, '$1<br>'));
    selectAgain(selection);
    selections.set(stateOf(blocksNow()), selection);
  }

  function toggleList(list) {
    if (inside(list)) changeBlocks((tag) => (tag === 'h3' ? tag : 'p'));
    else changeBlocks(() => list);
  }

  const formats = {
    bold: {
      isOn: () => !inside('h3') && document.queryCommandState('bold'),
      toggle: () => { if (!inside('h3')) command('bold'); },
    },
    italic: { isOn: () => document.queryCommandState('italic'), toggle: () => command('italic') },
    heading: {
      isOn: () => Boolean(inside('h3')),
      toggle: () => {
        const tag = inside('h3') ? 'p' : 'h3';
        changeBlocks(() => tag);
      },
    },
    bullets: { isOn: () => Boolean(inside('ul')), toggle: () => toggleList('ul') },
    numbers: { isOn: () => Boolean(inside('ol')), toggle: () => toggleList('ol') },
    link: { isOn: () => Boolean(linkInside()), toggle: () => (panel.hidden ? openPanel() : closePanel()) },
  };

  function remember() {
    const selection = document.getSelection();
    if (!selection.rangeCount || !area.contains(selection.anchorNode)) return;
    kept = selection.getRangeAt(0).cloneRange();
    for (const button of buttons) {
      button.setAttribute('aria-pressed', formats[button.dataset.format].isOn());
    }
    buttons[0].setAttribute('aria-disabled', Boolean(inside('h3')));
  }

  function select(range) {
    const selection = document.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  /** The focus goes to the text, with the selection as it was. */
  function backToText() {
    if (kept && document.activeElement === area) return;
    const range = kept?.cloneRange() || document.createRange();
    if (!kept) range.setStart(area.firstChild || area, 0);
    area.focus();
    select(range);
  }

  const wordsNow = () => read(area, true).map(({ runs }) => runs.map(({ text }) => text).join('')).join(' ').replace(/\s+/g, ' ');

  /** Who was already writing in the textarea goes on from the same place, or from the end. */
  function goOn() {
    const range = document.createRange();
    range.selectNodeContents(area.lastChild);
    range.collapse();
    const pieces = document.createNodeIterator(area, NodeFilter.SHOW_TEXT);
    for (let node = pieces.nextNode(); node; node = pieces.nextNode()) {
      const at = node.data.indexOf(SIGN);
      if (at < 0) continue;
      node.deleteData(at, 1);
      range.setStart(node, at);
      range.collapse(true);
      if (node.data) break;
      // An empty line needs its <br>
      if (!node.nextSibling) node.after(document.createElement('br'));
      range.setStartBefore(node.nextSibling);
      range.collapse(true);
      break;
    }
    area.focus();
    select(range);
    remember();
  }

  function toggle(format) {
    remember();
    backToText();
    remember();
    const words = wordsNow();
    // An error half way is for the check below: the text can be in pieces
    try { formats[format].toggle(); } catch (error) { console.error(error); }
    // Better a button that does nothing than a word lost, or in another place
    let steps = 0;
    for (; steps < 9 && wordsNow() !== words; steps++) command('undo');
    // The words did not come back: what was written before the button must not go away too
    if (wordsNow() !== words) while (steps--) command('redo');
    sync();
    if (panel.hidden) remember();
  }

  // ---- The link

  function say(words) {
    problem.textContent = words;
    if (words) address.setAttribute('aria-invalid', 'true');
    else address.removeAttribute('aria-invalid');
  }

  function openPanel() {
    const link = linkInside();
    address.value = link ? link.getAttribute('href') : '';
    panel.querySelector('[data-link=remove]').hidden = !link;
    say('');
    panel.hidden = false;
    linkButton.setAttribute('aria-expanded', 'true');
    address.focus();
    address.select();
  }

  function closePanel() {
    panel.hidden = true;
    linkButton.setAttribute('aria-expanded', 'false');
    backToText();
  }

  /** A link is changed or removed whole, also when only a part of it is selected. */
  function selectWholeLink() {
    const link = linkInside();
    if (!link) return;
    const range = kept.cloneRange();
    if (link.contains(range.startContainer)) range.setStart(link, 0);
    if (link.contains(range.endContainer)) range.setEnd(link, link.childNodes.length);
    select(range);
    kept = range.cloneRange();
  }

  const linkActions = {
    cancel: closePanel,
    remove() {
      closePanel();
      selectWholeLink();
      command('unlink');
    },
    apply() {
      const typed = address.value.trim();
      // "example.org/page" is enough. "name@example.org" is not a page.
      const hasScheme = /^[a-z][a-z\d+.-]*:(?!\d)/i.test(typed);
      const isPage = hasScheme || /^[^@/?#]+\.[^@/?#]+([/?#]|$)/.test(typed);
      const href = isPage && webAddress(hasScheme ? typed : `https://${typed}`);
      if (!href) {
        say(problem.dataset.words);
        address.focus();
        return;
      }
      closePanel();
      selectWholeLink();
      if (!kept.collapsed) return command('createLink', href);
      command('insertHTML', `<a href="${escaped(href)}">${escaped(typed)}</a>`);
      remember();
      // What is written next is not part of the link
      const link = inside('a');
      if (!link) return;
      const after = document.createRange();
      after.setStartAfter(link);
      select(after);
    },
  };

  panel.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    linkActions[button.dataset.link]();
    sync();
    remember();
  });
  panel.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closePanel();
    if (event.key !== 'Enter' || event.target !== address) return;
    event.preventDefault(); // it would send the whole form
    panel.querySelector('[data-link=apply]').click();
  });

  // ---- The toolbar: one stop for Tab, then the arrows

  bar.addEventListener('mousedown', (event) => event.preventDefault()); // the text keeps the focus
  bar.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button) toggle(button.dataset.format);
  });
  bar.addEventListener('keydown', (event) => {
    const here = buttons.indexOf(document.activeElement);
    const next = { ArrowRight: here + 1, ArrowLeft: here - 1, Home: 0, End: -1 }[event.key];
    if (next === undefined || here < 0) return;
    event.preventDefault();
    buttons[here].tabIndex = -1;
    buttons.at(next % buttons.length).tabIndex = 0;
    buttons.at(next % buttons.length).focus();
  });
  for (const button of buttons) {
    button.tabIndex = button === buttons[0] ? 0 : -1;
    if (button.dataset.key) button.title = (MAC ? '⌘' : `${template.dataset.ctrl}+`) + button.dataset.key;
  }

  // ---- The text

  area.addEventListener('input', ({ inputType }) => {
    // Not at every letter: in Chrome a new value ends the undo step, and Ctrl+Z would take
    // back one letter at a time
    clearTimeout(pause);
    pause = setTimeout(sync, 1000);
    const step = { historyUndo: 'undo', historyRedo: 'redo' }[inputType];
    // The browser puts its own selection after this event
    if (step) setTimeout(() => {
      const selection = selections.get(stateOf(blocksNow()));
      // Safari takes back all the commands of a button together: one more would be of the text before
      if (selection === HALFWAY) SAFARI || command(step);
      else if (selection) selectAgain(selection);
    });
  });
  document.addEventListener('selectionchange', remember);
  // In the empty editor Safari would delete the only paragraph, and the text would be in none
  const isEmpty = () => area.firstChild?.nodeName === 'P' && !area.textContent && area.querySelectorAll('br').length < 2;
  area.addEventListener('keydown', (event) => {
    // Here Safari sends no "beforeinput"
    if (event.key === 'Backspace' && isEmpty()) event.preventDefault();
    // A new line in the same paragraph: Safari would start another paragraph. Not on a touch
    // screen, where the keyboard can hold Shift by itself at the start of a sentence
    if (SAFARI && !navigator.maxTouchPoints && event.key === 'Enter' && event.shiftKey && !event.isComposing) {
      event.preventDefault();
      command('insertLineBreak');
      return;
    }
    if (!(MAC ? event.metaKey : event.ctrlKey) || event.altKey || event.shiftKey) return;
    const button = buttons.find(({ dataset }) => dataset.key === event.key.toUpperCase());
    if (!button) return;
    event.preventDefault();
    toggle(button.dataset.format);
  });
  // The browser has formats that the site does not keep, such as Ctrl+U
  area.addEventListener('beforeinput', (event) => {
    if (/^format(?!Bold|Italic)/.test(event.inputType)) event.preventDefault();
    if (/^delete/.test(event.inputType) && isEmpty()) event.preventDefault();
  });
  area.addEventListener('drop', (event) => event.preventDefault());
  area.addEventListener('paste', (event) => {
    event.preventDefault();
    const html = event.clipboardData.getData('text/html');
    let blocks = html ? read(parse(html), false) : [];
    if (!blocks.length) blocks = readPlain(event.clipboardData.getData('text/plain'));
    if (!blocks.length) return;
    const isInline = blocks.length === 1 && blocks[0].tag === 'p';
    // With a <br> Chrome would start a new paragraph
    command('insertHTML', (isInline ? writeRuns(blocks[0].runs) : write(blocks)).replaceAll('<br>', '\n'));
  });

  // ---- From here on the editor is in the page: nothing above has changed it

  const isWriting = document.activeElement === textarea;
  const { value, selectionEnd } = textarea;
  const canMark = isWriting && mark.value !== 'html';
  fill(canMark ? value.slice(0, selectionEnd) + SIGN + value.slice(selectionEnd) : value);
  label.id = `${textarea.id}_label`;
  area.id = `${textarea.id}_editor`;
  area.setAttribute('aria-labelledby', label.id);
  for (const name of ['aria-invalid', 'aria-required']) {
    if (textarea.hasAttribute(name)) area.setAttribute(name, textarea.getAttribute(name));
  }
  // The help says how to write in the textarea: only the error, if there is one, is left
  const help = document.getElementById(`${textarea.id}_helptext`);
  const described = (textarea.getAttribute('aria-describedby') || '').split(' ').filter((id) => id && id !== help?.id);
  if (described.length) area.setAttribute('aria-describedby', described.join(' '));
  if (help) help.hidden = true;
  label.addEventListener('click', () => area.focus());
  area.style.minHeight = `${textarea.offsetHeight}px`;
  textarea.after(editor);
  textarea.hidden = true;
  mark.value = 'html';
  if (isWriting) goOn();
  sync();
  command('defaultParagraphSeparator', 'p');
  command('styleWithCSS', false);
  // Who sends the form or leaves the page does not wait for the end of the pause
  const syncNow = () => pause && sync();
  area.addEventListener('blur', syncNow);
  document.addEventListener('visibilitychange', syncNow);
  window.addEventListener('pagehide', syncNow);
  textarea.form.addEventListener('formdata', ({ formData }) => {
    if (!pause) return;
    sync();
    formData.set(textarea.name, sent); // the data was read before this event
  });
  // To who comes back to the page Chrome returns the text of the fields only now
  window.addEventListener('pageshow', () => {
    if (textarea.value !== sent) fill();
  });
}

if (document.execCommand) document.querySelectorAll('template[data-text-editor]').forEach(start);
