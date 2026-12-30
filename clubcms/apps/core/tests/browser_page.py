"""Read the forms of a page as a browser does. The test client does not look at them."""

from html.parser import HTMLParser


class BrowserPage(HTMLParser):
    """The forms of a page, the controls of each one, and the forms inside a form."""

    def __init__(self, html):
        super().__init__()
        self.forms, self.controls, self.nested = [], [], []
        self._form = self._button = None
        self._templates = 0
        self.feed(html)
        by_id = {form["id"]: form for form in self.forms if "id" in form}
        for control in self.controls:
            if "form" in control:
                control["owner"] = by_id.get(control["form"])

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self._templates += tag == "template"
        if self._templates:
            return
        if tag == "form" and self._form:
            self.nested.append(attrs.get("action") or attrs.get("method"))
        elif tag == "form":
            self._form = attrs
            self.forms.append(attrs)
        elif tag in ("button", "input", "select", "textarea"):
            control = {"type": "submit" if tag == "button" else "text", **attrs}
            control |= {"owner": self._form, "text": control.get("value") or ""}
            self.controls.append(control)
            if tag == "button":
                self._button = control
                control["text"] = ""

    def handle_endtag(self, tag):
        self._templates -= tag == "template"
        if tag == "form":
            self._form = None
        elif tag == "button":
            self._button = None

    def handle_data(self, data):
        if self._button:
            self._button["text"] = f"{self._button['text']} {data}".strip()

    def submits(self, form=None):
        """The submit buttons, in order: Enter in a text field presses the first."""
        return [
            control
            for control in self.controls
            if control["type"] == "submit" and (form is None or control["owner"] is form)
        ]

    def button(self, text):
        [found] = [button for button in self.submits() if button["text"].startswith(text)]
        return found

    def press(self, client, text, **typed):
        """Send what the browser sends for this button, without JavaScript."""
        button = self.button(text)
        form = button["owner"]
        assert form, f"{text}: the button has no form"
        data = {
            control["name"]: control.get("value") or ""
            for control in self.controls
            if control["owner"] is form and control.get("name") and control["type"] != "submit"
        }
        assert set(typed) <= set(data), f"{text}: the form does not send {set(typed) - set(data)}"
        if button.get("name"):
            data[button["name"]] = button.get("value") or ""
        return client.post(button.get("formaction") or form["action"], data | typed)
