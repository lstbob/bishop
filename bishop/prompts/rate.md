# Rate the size of the work for {{owner}}/{{repo}}#{{number}}

## Issue

Title: {{issue_title}}

{{issue_body}}

## What to do

Rate how large and how difficult the code change is. Look at the repository only as much as you need: find the files that the change touches. Do not write a plan. Do not change a file.

Rate by the size and the risk of the code change, not by the topic. An issue about security is not complex because of its topic.

- `simple`: one or two files, or a configuration or documentation change. No new design.
- `medium`: several files in one service, with new tests. The design is clear from the issue.
- `complex`: a design change across layers or across more than one repository, new domain concepts, or a data migration.

Give the rating and one sentence with the reason.
