# TaskBoard API

TaskBoard keeps projects and their tasks.

## Projects

Create a project with `POST /projects`. The project `key` consists of 2 to 5
uppercase Latin letters, for example `CORE` or `WEB`. Project names must be
unique; a duplicate name is rejected with 409. A project that still has tasks
cannot be deleted (`DELETE /projects/{projectId}` returns 409).

## Tasks

Tasks are created with `POST /projects/{projectId}/tasks`.
The `priority` is an integer between 1 and 5, where 1 is the most urgent.
The `status` of a task is one of `todo`, `in_progress` or `done`; new tasks are
`todo` by default. A task cannot be created directly in status `done` — such a
request is rejected with 422. The optional `due_date` uses the format YYYY-MM-DD
and cannot be in the past (422).

`GET /projects/{projectId}/tasks` lists tasks and can be filtered by `status`.

## Task workflow

Tasks are updated with `PATCH /tasks/{taskId}`. Once a task is `done` it cannot
be moved back to `todo` or `in_progress`; the API answers 409.
`DELETE /tasks/{taskId}` removes a task permanently.

## Statistics

`GET /projects/{projectId}/stats` returns the number of `total`, `done` and
`open` tasks of a project as integers.
