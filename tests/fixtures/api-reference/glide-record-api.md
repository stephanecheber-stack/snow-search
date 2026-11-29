---
title: "GlideRecord API"
description: "Server-side API to query and update records in a table."
product: "API reference"
topic_type: "reference"
breadcrumb: ["API reference", "Server scoped"]
last_updated: "2026-08-20"
release: "australia"
canonical_url: "https://www.servicenow.com/docs/r/australia/api-reference/glide-record-api.html"
---

# GlideRecord API

GlideRecord is used to query a table on the server.

## GlideRecord - addQuery(String name, Object value)

Adds a filter to the query. Use it before calling query().

### Parameters

| Name | Type |
|---|---|
| name | String |

### Example

```
var gr = new GlideRecord('incident');
gr.addQuery('active', true);
gr.query();
```

## GlideRecord - insert()

Inserts a new record with the field values that were set. Returns the sys\_id.

## GlideRecord - deleteRecord()

Deletes the current record.
