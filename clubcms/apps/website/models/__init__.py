# Website models package
from .pages import (  # noqa: F401
    AboutPage,
    BoardPage,
    ContactPage,
    EventDetailPage,
    EventPageTag,
    EventsPage,
    GalleryPage,
    HomePage,
    MembershipPlansPage,
    NewsIndexPage,
    NewsPage,
    NewsPageTag,
    PressPage,
    PrivacyPage,
    SaleConditionsPage,
    TransparencyPage,
)

from .snippets import (  # noqa: F401
    AidSkill,
    BrandAsset,
    ColorScheme,
    EventCategory,
    FAQ,
    Footer,
    FooterMenuItem,
    FooterSocialLink,
    Navbar,
    NavbarItem,
    NewsCategory,
    PartnerCategory,
    PhotoTag,
    PressRelease,
    Product,
    Testimonial,
)

from .partners import PartnerIndexPage, PartnerPage  # noqa: F401

from .verification import VerificationLog  # noqa: F401

from .uploads import PhotoAlbum, PhotoUpload  # noqa: F401

from .settings import SiteSettings, PaymentSettings  # noqa: F401

from .contact import ContactMessage  # noqa: F401

from .jobs import LastRun  # noqa: F401

from .newsletter import (  # noqa: F401
    NewsAnnouncement,
    NewsletterCategory,
    NewsletterDelivery,
    NewsletterPage,
    NewsletterSubscription,
    SentNewsletter,
)
