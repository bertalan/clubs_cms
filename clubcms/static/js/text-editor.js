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
const BLOCK = /^(ADDRESS|ARTICLE|ASIDE|BLOCKQUOTE|CAPTION|CENTER|D[DLT]|DIV|FIELDSET|FIGCAPTION|FIGURE|FOOTER|FORM|H[1-6R]|HEADER|LI|MAIN|NAV|[OU]L|P|PRE|SECTION|TABLE|TR)$/;
const LEFT_OUT = /^(AUDIO|BUTTON|CANVAS|HEAD|IFRAME|MATH|NOSCRIPT|OBJECT|SCRIPT|SELECT|STYLE|SVG|TEMPLATE|TEXTAREA|VIDEO)$/i;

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
  return {
    bold: weight ? weight >= 600 : format.bold || /^(B|STRONG)$/.test(name),
    italic: slant ? slant !== 'normal' : format.italic || /^(I|EM)$/.test(name),
    href: name === 'A' ? webAddress(node.getAttribute('href') || '') : format.href,
    heading: format.heading || HEADING.test(name),
    // A list inside a list becomes part of it. Chrome can leave an item outside its list.
    list: format.list || (LIST.test(name) ? name.toLowerCase() : name === 'LI' ? 'ul' : wordList(node)),
    inItem: format.inItem || name === 'LI',
    // In the editor, as in <pre>, the end of a line in the text is the end of a line
    lines: format.lines || name === 'PRE',
  };
}

function read(root, lines) {
  const blocks = [];
  let block = null;
  let newLine = false; // before the next words of the same block

  function add(text, format) {
    text = text.replace(/[\u200b\ufeff]/g, '').replace(format.lines ? /[ \t\r\f]+/g : /[ \t\r\n\f]+/g, ' ');
    if (!block || newLine) text = text.trimStart();
    if (!text) return;
    if (!block) blocks.push(block = { tag: format.list || (format.heading ? 'h3' : 'p'), runs: [] });
    else if (newLine) {
      newLine = false;
      endLine(format);
    }
    const last = block.runs.at(-1);
    if (/[ \n]$/.test(last?.text)) text = text.replace(/^ /, '');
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

  const plain = { bold: false, italic: false, href: '', heading: false, list: '', inItem: false, lines };
  for (const child of root.childNodes) visit(child, plain);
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
    html += `<${list ? 'li' : tag}>${writeRuns(runs)}</${list ? 'li' : tag}>`;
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

  /** From the textarea to the editor. */
  function fill() {
    const blocks = mark.value === 'html' ? read(parse(textarea.value), false) : readPlain(textarea.value);
    area.replaceChildren(...parse(write(blocks) || '<p><br></p>').childNodes);
  }

  /** From the editor to the textarea. */
  function sync() {
    sent = write(read(area, true));
    textarea.value = sent;
  }

  /** The element of this kind where the selection starts. */
  function inside(selector) {
    if (!kept) return null;
    const { startContainer: node, startOffset } = kept;
    const at = node.nodeType === Node.TEXT_NODE ? node.parentElement : node.childNodes[startOffset] || node;
    const found = (at.closest ? at : at.parentElement).closest(selector);
    return found && area.contains(found) ? found : null;
  }

  const linkInside = () => [...area.querySelectorAll('a')].find((link) => kept?.intersectsNode(link));

  /** Runs a command that the next one starts from. */
  function change(name, value) {
    command(name, value);
    remember();
  }

  /**
   * Does something to each block of this kind in the selection, one at a time: of more blocks
   * together the browsers make lines of one. Then selects them all again.
   */
  function forEachBlock(kind, action) {
    const { startContainer, endContainer, endOffset } = kept;
    // A triple click ends at the start of the next block, which is not part of it
    const blocks = [...area.querySelectorAll(kind)].filter((block) => kept.intersectsNode(block)
      && !block.querySelector('ul, ol')
      && (block.contains(startContainer) || endOffset || !block.contains(endContainer)));
    const endsInside = blocks.some((block) => block.contains(endContainer));
    const range = document.createRange();
    const made = blocks.map((block) => {
      if (blocks.length > 1) {
        range.selectNodeContents(block);
        select(range);
      }
      action(block);
      return inside('p, h3');
    });
    if (made.length < 2 || made.includes(null)) return;
    range.setStart(made[0], 0);
    if (endsInside) range.setEnd(made.at(-1), made.at(-1).childNodes.length);
    else range.setEnd(endContainer, endOffset);
    select(range);
    remember();
  }

  const leaveList = () => forEachBlock('li', (item) => {
    change(item.parentElement.localName === 'ol' ? 'insertOrderedList' : 'insertUnorderedList');
    change('formatBlock', '<p>');
  });

  const toggleList = (name, tag) => () => {
    if (inside(tag)) return leaveList();
    forEachBlock('h3', () => change('formatBlock', '<p>'));
    command(name);
  };

  const formats = {
    bold: {
      isOn: () => !inside('h3') && document.queryCommandState('bold'),
      toggle: () => { if (!inside('h3')) command('bold'); },
    },
    italic: { isOn: () => document.queryCommandState('italic'), toggle: () => command('italic') },
    heading: {
      isOn: () => Boolean(inside('h3')),
      toggle: () => {
        const tag = inside('h3') ? '<p>' : '<h3>';
        leaveList();
        forEachBlock('p, h3', () => change('formatBlock', tag));
      },
    },
    bullets: { isOn: () => Boolean(inside('ul')), toggle: toggleList('insertUnorderedList', 'ul') },
    numbers: { isOn: () => Boolean(inside('ol')), toggle: toggleList('insertOrderedList', 'ol') },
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

  function toggle(format) {
    backToText();
    remember();
    formats[format].toggle();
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
      change('insertHTML', `<a href="${escaped(href)}">${escaped(typed)}</a>`);
      // What is written next is not part of the link
      const after = document.createRange();
      after.setStartAfter(inside('a'));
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

  area.addEventListener('input', sync);
  document.addEventListener('selectionchange', remember);
  area.addEventListener('keydown', (event) => {
    if (!(MAC ? event.metaKey : event.ctrlKey) || event.altKey || event.shiftKey) return;
    const button = buttons.find(({ dataset }) => dataset.key === event.key.toUpperCase());
    if (!button) return;
    event.preventDefault();
    toggle(button.dataset.format);
  });
  // The browser has formats that the site does not keep, such as Ctrl+U
  area.addEventListener('beforeinput', (event) => {
    if (/^format(?!Bold|Italic)/.test(event.inputType)) event.preventDefault();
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

  fill();
  label.id = `${textarea.id}_label`;
  area.id = `${textarea.id}_editor`;
  area.setAttribute('aria-labelledby', label.id);
  for (const name of ['aria-describedby', 'aria-invalid', 'aria-required']) {
    if (textarea.hasAttribute(name)) area.setAttribute(name, textarea.getAttribute(name));
  }
  label.addEventListener('click', () => area.focus());
  area.style.minHeight = `${textarea.offsetHeight}px`;
  textarea.after(editor);
  textarea.hidden = true;
  mark.value = 'html';
  sync();
  command('defaultParagraphSeparator', 'p');
  command('styleWithCSS', false);
  // To who comes back to the page Chrome returns the text of the fields only now
  window.addEventListener('pageshow', () => {
    if (textarea.value !== sent) fill();
  });
}

if (document.execCommand) document.querySelectorAll('template[data-text-editor]').forEach(start);
