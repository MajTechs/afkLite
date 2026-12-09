# Can't show member avatars in the web app

Uploading an avatar works (`PUT /me/avatar` gives back a filename, and `/me` has it in `avatar`), but there's no way to actually get the image back, so the web app shows a grey circle everywhere.

Could we get an endpoint to download an avatar by its filename, e.g. `GET /avatars/<filename>`? We want to show avatars next to names on the reading-group and holds pages, so any signed-in member should be able to load them, not just the owner.
