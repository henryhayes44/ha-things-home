# Things (unofficial) for Home Assistant

Shows the open to-dos that carry one tag in Things 3 as a Home Assistant to-do list, and can write changes back.

It uses the private sync service of the Things apps. Cultured Code does not document or support this, and it can stop
working at any time. A malformed write can damage a Things account, so try it on a separate account first.

- The option "Add a second list with every open to-do" adds `todo.things_all`, with each to-do's project, area, tags and
  deadline in its description. It is hidden from dashboards, but any user or app with access to Home Assistant can read
  it. To-dos added there get no tag, and deleting there moves a to-do to the Things Trash. Notes and checklists are left out.
- It starts read-only. Turn on "Allow changes to Things" in the integration's options.
- The tag must already exist in Things.
- A to-do added without a date is scheduled for today, in Home Assistant's time zone.
- Deleting on the tagged list only removes the tag. A to-do added less than a minute earlier goes to the Things Trash instead.
- Repeating to-dos are shown but can only be changed in Things.
- A time of day is kept in the title, because reminders are not supported.
- If Things starts syncing in a newer format, the integration stops writing.
- The email, password and a copy of task titles, dates, tags, projects and areas are stored in Home Assistant's `.storage` folder.

The wire format follows [arthursoares/things-cloud-sdk](https://github.com/arthursoares/things-cloud-sdk) (MIT).

Tests: `pip install pytest-homeassistant-custom-component==0.13.375 && python -m pytest`
