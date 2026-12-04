{{ partial "md-doc.html" (dict "page" . "title" .Title "lead" .Params.description "body" .RawContent) | safeHTML }}
