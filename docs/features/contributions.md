# Contributions

Members send content and staff decide what goes online. Nothing that a member sends is
published by itself.

## Stories, news and events

The "Contributions" page requires sign-in and shows the user's own submissions. An active
member can send:

- a story, which becomes a `ContributionPage`
- a news article or an event, as a draft in its own section

Staff find the drafts in the Wagtail admin, edit them and publish them. Publishing a news
article can also [send a newsletter](notifications.md#news-pages).

A member whose products allow photos can add a cover image to an article or an event. The
image waits without a public address, like the [photos](#photos). The page editor shows it to
the staff, and publishing the page approves it. If the staff choose another cover image, or
reject this one in the photo moderation queue, the member's image is deleted.

## Photos

| Action | User | Active member | Staff |
|---|---|---|---|
| See the public albums | yes | yes | yes |
| Send photos | no | yes, if their products allow it | same as a member |
| See the state of their own photos | yes | yes | yes |
| Approve or reject | no | no | yes |

Members send JPEG, PNG or WebP files of 10 MB at most. A JPEG can have up to 52 megapixels,
the other formats fewer; the limit is `PHOTO_MAX_PIXELS` in the settings. The site keeps a
copy without metadata, at most 4096 pixels wide or high; if a JPEG holds several pictures, only
the first one. The same rules apply to the cover images of articles and events.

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

### Images of the staff

An image that the staff add in the admin loses its metadata as well: in the images section, in
the chooser of a page, and when a new file replaces the old one. The site does not save its
position and asks nobody about it. The limits on pixels and size are the ones above.

- A GIF is stored as it is, to keep the animation. If it holds a position, it is refused.
- An animated PNG or WebP keeps only its first picture.
- AVIF files, and files that the site cannot read, are refused with a message.

`clean_photo_uploads --apply` also cleans the images added before this rule, if their file holds
a position. Nobody gets a notice about them. It lists by number the images that it cannot
clean: the staff must replace those by hand.

### After the approval

An approved photo enters the image library. To show it in the gallery, move it to an album:
see [collections and gallery](../content-model.md#collections-and-gallery).

## Duties of the staff

- Read the text and check links before you publish.
- Look at every photo before you approve it. Visitors can see an approved photo without an
  account.
