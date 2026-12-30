"""
A ReportLab canvas that also writes what a screen reader needs.

ReportLab draws, but has no commands for the tags of a PDF. It does write the objects
that a document asks for: its catalogue accepts ``StructTreeRoot`` and ``MarkInfo``, and
``addLiteral`` puts the marks of ISO 32000-1, chapter 14.7, around what is drawn. The
tree here has one level, enough for a card: a document and its elements, in the order in
which they are drawn.

The file declares PDF/UA-1, the standard for accessible documents. The declaration is
true only while every drawing is inside ``tag`` or ``decoration``, every figure has an
alternative and every font is in the file: the tests check it.
"""

from contextlib import contextmanager
from xml.sax.saxutils import escape

from reportlab.pdfbase.pdfdoc import (
    PDFArray,
    PDFDictionary,
    PDFName,
    PDFStream,
    PDFString,
)
from reportlab.pdfgen.canvas import Canvas

METADATA = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:pdfuaid="http://www.aiim.org/pdfua/ns/id/">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{title}</rdf:li></rdf:Alt></dc:title>
<dc:creator><rdf:Seq><rdf:li>{author}</rdf:li></rdf:Seq></dc:creator>
<dc:language><rdf:Bag><rdf:li>{language}</rdf:li></rdf:Bag></dc:language>
<pdfuaid:part>1</pdfuaid:part>
</rdf:Description>
</rdf:RDF>
</x:xmpmeta>
<?xpacket end="r"?>
"""


class TaggedCanvas(Canvas):
    """
    Draw inside ``tag`` what people read, and inside ``decoration`` the rest.

    The order of the calls is the order of reading.
    """

    def __init__(self, *args, language, **kwargs):
        super().__init__(*args, lang=language, pdfVersion=(1, 7), **kwargs)
        self._language = language
        self._document = self._indirect(Type="StructElem", S="Document")
        self._elements = []
        # For each page, its elements in the order of their marks.
        self._marks = [[]]

    @contextmanager
    def tag(self, kind, alternative="", box=None):
        """
        What is drawn inside is one element: ``H1``, ``P``, ``Figure``.

        A figure needs the ``alternative`` that is read in its place and its ``box``:
        left, bottom, right, top.
        """
        marks = self._marks[-1]
        element = self._indirect(
            Type="StructElem",
            S=kind,
            P=self._doc.Reference(self._document),
            Pg=self._doc.thisPageRef(),
            K=len(marks),
        )
        if alternative:
            element.dict["Alt"] = PDFString(alternative)
        if box:
            element.dict["A"] = PDFDictionary(
                {"O": PDFName("Layout"), "BBox": PDFArray([round(x, 2) for x in box])}
            )
        self.addLiteral(f"/{kind} <</MCID {len(marks)}>> BDC")
        yield
        self.addLiteral("EMC")
        marks.append(self._doc.Reference(element))
        self._elements.append(self._doc.Reference(element))

    @contextmanager
    def decoration(self):
        """What is drawn inside is skipped by a screen reader."""
        self.addLiteral("/Artifact BMC")
        yield
        self.addLiteral("EMC")

    def showPage(self):
        super().showPage()
        page = self._doc.Pages[-1]
        # Two entries that ReportLab does not know: which row of the tree belongs to
        # the page, and the order in which the Tab key goes through it.
        page.__NoDefault__ = [*page.__NoDefault__, "StructParents", "Tabs"]
        page.StructParents = len(self._marks) - 1
        page.Tabs = PDFName("S")
        self._marks.append([])

    def save(self):
        self._document.dict["K"] = PDFArray(self._elements)
        rows = []
        for number, marks in enumerate(self._marks[:-1]):
            rows += [number, PDFArray(marks)]
        root = self._indirect(
            Type="StructTreeRoot",
            K=PDFArray([self._doc.Reference(self._document)]),
            ParentTree=self._doc.Reference(PDFDictionary({"Nums": PDFArray(rows)})),
            ParentTreeNextKey=len(rows) // 2,
        )
        self._document.dict["P"] = self._doc.Reference(root)
        self._doc.Catalog.StructTreeRoot = root
        self._doc.Catalog.MarkInfo = PDFDictionary({"Marked": "true"})
        self._doc.Catalog.Metadata = self._metadata()
        super().save()

    def _metadata(self):
        """Title, author and language again, in the form that newer programs read."""
        values = {
            "title": self._doc.info.title,
            "author": self._doc.info.author,
            "language": self._language,
        }
        text = METADATA.format(**{name: escape(v) for name, v in values.items()})
        kind = {"Type": PDFName("Metadata"), "Subtype": PDFName("XML")}
        return PDFStream(PDFDictionary(kind), text.encode())

    def _indirect(self, **entries):
        """A dictionary of its own in the file, so that others can point to it."""
        for name in ("Type", "S"):
            if name in entries:
                entries[name] = PDFName(entries[name])
        dictionary = PDFDictionary(entries)
        self._doc.Reference(dictionary)
        return dictionary
