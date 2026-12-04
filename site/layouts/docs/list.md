{{ $doc := partial "repo-doc.html" "guide/README.md" }}{{ partial "md-doc.html" (dict "page" . "title" $doc.title "lead" $doc.lead "body" $doc.body) | safeHTML }}
