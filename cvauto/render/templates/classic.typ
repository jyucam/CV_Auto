#let doc = json(bytes(sys.inputs.at("cv")))
#let page-height-pt = 842
#let margin-pt = 38
#let line-pitch-pt = 12
#set page(width: 595pt, height: page-height-pt * 1pt, margin: (x: 46pt, y: margin-pt * 1pt))
#set text(font: ("Arial", "Liberation Sans", "DejaVu Sans"), fill: black, size: 9.5pt,
  top-edge: 8pt, bottom-edge: -2pt)
#set par(leading: 2pt, spacing: 4pt)
#set document(title: "Curriculum Vitae")
#show list: set block(above: 0pt, below: 0pt)
#show heading: it => block(
  width: 100%,
  above: 10pt,
  below: 4pt,
  inset: (bottom: 2.5pt),
  stroke: (bottom: 0.6pt + black),
  sticky: true,
  text(size: 9.5pt, weight: "bold", tracking: 0.6pt, upper(it.body)),
)

#block(width: 100%, below: 6pt, inset: (bottom: 5pt), stroke: (bottom: 0.9pt + black))[
  #let fields = ("email", "phone", "location", "linkedin", "github", "website").map(
    key => doc.contact.at(key, default: ""),
  ).filter(value => value != "")
  #stack(
    spacing: 3pt,
    text(size: 18pt, top-edge: "ascender", bottom-edge: "descender", weight: "bold",
      doc.contact.at("name", default: "")),
    text(size: 8.5pt, fields.join(" | ")),
  )
]

#let entry(value) = {
  let parts = value.split(" — ")
  if parts.len() > 1 {
    [#strong(parts.first()) — #parts.slice(1).join(" — ")]
  } else {
    text(value)
  }
}
#for section in doc.sections {
  heading(level: 1, section.heading)
  let entries = section.bullets.map(bullet => entry(bullet.text))
  if entries.len() > 0 {
    if lower(section.heading) == "technical skills" {
      block(above: 0pt, below: 0pt, entries.join([; ]))
    } else {
      list(marker: [•], body-indent: 4pt, tight: false, spacing: 3pt, ..entries)
    }
  }
}
#block(height: 0pt, above: 0pt, below: 0pt)[#context {
  let pos = here().position()
  [#metadata((page: pos.page, y: pos.y.pt(), bottom: page-height-pt - margin-pt,
              usable: page-height-pt - 2 * margin-pt, line_pitch: line-pitch-pt)) <cv-end>]
}]
