# Contributions

Members send content and staff decide what goes online. Nothing that a member sends is
published by itself.

## Stories, news and events

The "Contributions" page shows the user's own submissions, each one once, in the language
of the page when there is a translation. An active member can send:

- a story, which becomes a `ContributionPage`
- a news article or an event, as a draft in its own section

Everybody else reads there why they cannot, with a link to what they can do: log in, become a
member, renew, or contact the club if the card is suspended. Who can add the same page in the
admin has a link to do it, also without a membership. The form refuses with the same words:
`why_no_contributions()` in `apps/members/access.py` decides and explains, from
`ClubUser.membership_problem`, which is also the rule of `is_active_member`.

The home page of the admin shows the staff how many photos, membership requests and contributions
wait for a decision. Each person sees only what they can decide: the photos need the staff status,
the requests the permission to change them, the contributions the permission to publish in that
part of the site. Each line has a link to the list. A cover image counts with its page, not with
the photos.

In the list of the contributions there are the drafts sent from the site, also those of an
administrator: the history of the page has the line "Sent from the site". A draft written in the
admin is not there. A page sent before that line existed is there if its author cannot enter the
admin. A draft that was published once, or has a date to go online, is not there, and a translation
is not a second contribution.

Staff find the drafts in the Wagtail admin, edit them and publish them. To publish a story also
marks it as approved, with the name of who did it. To refuse one, they choose "Rejected" in its
settings and save the draft: it leaves the list. Publishing a news
article can also [send a newsletter](notifications.md#news-pages).

A member whose products allow photos can add a cover image to an article or an event. The
image waits without a public address, like the [photos](#photos). The page editor shows it to
the staff, and publishing the page approves it. If the staff choose another cover image, or
reject this one in the photo moderation queue, the member's image is deleted.

### The text editor

The main text of the three forms has a small editor: bold, italic, subheading, bulleted and
numbered list, link. A text pasted from Word, Google Docs or a web page keeps these formats and
loses the rest. The staff find the text already formatted in the usual editor of the admin.

The editor is a file of ours without libraries, `static/js/text-editor.js`, with its markup and
words in `templates/account/includes/text_editor.html`. It uses nothing of Wagtail. It hides the
textarea and its help, writes the text in it, and sends the field `body_format` with the value `html`.
Without JavaScript, or if the script does not start, there is the plain textarea, the field stays
empty, and the site treats the text as plain text.

The textarea gets the text when the typing stops for a second, and at once when the focus leaves, when
the form is sent or when the page is left. Not at every letter: in Chrome each Ctrl+Z would then take
back one letter. Another script that needs the last text reads it with `new FormData(form)`.

A subheading and a list apply to whole paragraphs. The browsers have commands for them, but on more
paragraphs, or on a paragraph of more lines, they can move or join words. So the script writes those
paragraphs again with one command, and one Ctrl+Z takes it back. If a word would be lost all the
same, the button does nothing.

Safari, and every browser on an iPhone, has its own ways: it takes back all the commands of a button
with one undo, it can freeze on a list inside a list, and it deletes the last paragraph of an empty
text. The script recognises it (`SAFARI`) where these need another road. No test of the suite runs the
script: after a change, try it by hand in Chrome, Firefox and Safari.

The site does not trust the browser: with that value, `clean_member_html()` in
`apps/core/member_text.py` writes the text again with `p`, `br`, `h3`, `b`, `i`, `ul`, `ol`, `li`,
and `a` with an `http` or `https` address. Other headings, paragraphs and lists become one of
these, and the rest loses its tags or is left out. A formatted text has at most 200,000 characters,
tags included. A longer one is refused and comes back whole, so that the person can shorten it: it
is never stored, and the page has it only inside the textarea. The editor of the admin opens a
stored text and saves it again without a loss: `test_member_text.py` checks it with the version of
Wagtail in use.

## Photos

| Action | User | Active member | Staff |
|---|---|---|---|
| See the public albums | yes | yes | yes |
| Send photos | no | yes, if their products allow it | same as a member |
| See the state of their own photos | yes | yes | yes |
| Approve or reject | no | no | yes |

The gallery page and the "Contributions" page have the links to send photos and to see one's own. Who
cannot send them reads why in the gallery, with what to do about it: `why_no_photos()` in
`apps/members/access.py`, the same function that closes the form.

Members send JPEG, PNG, WebP, AVIF or GIF files of 10 MB at most, up to 20 files and 20 MB at a
time. A demo site has [limits of its own](../operations.md#limits-for-visitors). A JPEG can have up to 52
megapixels, the other formats fewer; the limit is `PHOTO_MAX_PIXELS` in the settings. The site
keeps a copy without metadata, at most 4096 pixels wide or high; if a JPEG holds several
pictures, only the first one. The same rules apply to the cover images of articles and events.

An animated PNG, WebP, GIF or AVIF keeps all its pictures, their times and the loop, and an AVIF
photo keeps its quality and its size: the site removes the metadata from the file without
writing the pictures again.

### Messages about photos

When a member sends photos, the people who can approve them get one message, whatever the number
of photos. They are the active accounts with `is_staff` and the superusers, with an email address:
`is_photo_moderator()` in `apps/website/models/uploads.py` is the one rule for the message and for
the pages of the moderation. The message says how many photos of other people wait, without the covers of the contributions,
and has no names. If more photos arrive before it leaves, or the staff decide about some, a new
message takes its place. If none is left, no message leaves.

The author gets one message with the decisions of the staff: the photos that are approved, and
those that are not, with the reason if the staff wrote one. It leaves half an hour after the
first decision, or with the digest that the author chose. Its unsubscribe link stops only
these messages. Nobody gets a message about their own photos or decisions. The code is in
`apps/website/services_photo_notices.py`.

### Animations in the pages

An animation moves in the image block, inside a text, in the window that opens from a gallery,
and in a gallery whose photos do not open. Covers, cards, portraits, logos, emails and the
thumbnails of an album show its first picture only.

- The page starts with the first picture, still. `static/js/animation.js` loads the moving
  version when the picture is on the screen, and shows a button that stops it and starts it
  again. Without JavaScript nothing moves.
- Visitors whose device asks for less motion, or for less data, see the first picture and can
  start the animation with the button.
- The moving version is a WebP of 800 pixels at most, made the first time that a browser asks
  for it; who asks in the meantime waits for the same one. If its pictures have more than 12
  million pixels together they are made smaller, so that nobody waits long. An animation over
  3 MB after that, or with a side so short that the button would cover it, stays still. The
  limits are in `apps/core/animations.py`.

### When a photo cannot be kept whole

An animation can have at most 1000 pictures, and `PHOTO_MAX_PIXELS` counts the pixels of all of
them. If it has more, or if the metadata cannot be removed without breaking the file, the form
says what would be lost and asks whether to go on. Whoever goes on sends only the first picture;
an AVIF photo is saved again, with a little less quality and at most 2048 pixels wide or high.
The question works without JavaScript, and the other photos sent together do not need to be
chosen again.

Until the answer nothing is public and nothing reaches the staff. The smaller version waits,
already without metadata, in the `held_photos` folder of the private storage, and only the person
who sent the photo can use it. It is deleted as soon as that person refuses it, sends another
photo or saves the form with it; without an answer, a daily job deletes it after one day. The
metadata never stay in the file: that is not one of the choices.

A photo that waits for approval has no public address. Only the person who sent it and the
staff can see the preview, and for a cover image also whoever may edit its page in the admin.
A rejection can carry a reason, which the member reads next to the photo. The file of a
rejected photo is deleted; an older photo that the staff already use on a page or in an album
stays there.

If the file of a photo is missing or damaged, approval shows a message and the photo stays in
the queue. A page is published without its cover image in the same case.

### Where a photo was taken

A stored photo never contains its GPS position. A member who wants to keep it ticks a box
when sending the photos, and the site saves latitude and longitude in the database. Without
the tick the position is not read at all.

Only the author and the staff see a saved position, in "My uploads" and in the moderation
queue. No public page, feed or search shows it. The author can delete it at any time.
Rejecting the photo or deleting the member deletes it too.

For the photos and the cover images sent before this choice existed, `clean_photo_uploads
--apply` moves the position from the file to the database and sends each author one notice.
The author has 90 days to keep or delete it, in "My uploads", and until then is the only one
who sees it. A position without an answer is deleted by a daily job, and is no longer shown
after the deadline even if the job does not run. Run the command without `--apply` first: it
lists what it would do.

"My uploads" is part of the gallery. While no gallery page is online the authors would have no
place to answer, so the command sends no notice and says so. The positions stay private and the
daily job deletes them after the same 90 days. If the page goes online before, run the command
again: it asks the authors then, and the deadline does not move.

### Images of the staff

An image that the staff add in the admin loses its metadata as well: in the images section, in
the chooser of a page, and when a new file replaces the old one. The site does not save its
position and asks nobody about it. The limits, the formats and the question about a file that
cannot be kept whole are the ones above. On the page that uploads several images, each file has
its own question. Files that the site cannot read are refused with a message.

`clean_photo_uploads --apply` also cleans the images added before this rule, if their file holds
a position. Nobody gets a notice about them. It lists by number the images that it cannot
clean: the staff must replace those by hand.

### After the approval

An approved photo enters the image library, in the album of the event that the member chose, and
the gallery shows it at once. Without an event, or if the event is not public, it goes into the
"Member photos" album. A cover image is not a photo of the gallery and stays in the "Root"
collection. See [collections and gallery](../content-model.md#collections-and-gallery).

## Duties of the staff

- Read the text and check links before you publish.
- Look at every photo before you approve it. Visitors can see an approved photo without an
  account.
