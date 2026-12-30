#let doc = json(bytes(sys.inputs.at("cl")))
#let page-height-pt = 842
#let margin-pt = 52
#let line-pitch-pt = 15
#set page(width: 595pt, height: page-height-pt * 1pt, margin: (x: 58pt, y: margin-pt * 1pt))
#set text(font: ("Arial", "Liberation Sans", "DejaVu Sans"), size: 11pt, top-edge: 9pt, bottom-edge: -3pt)
#set par(leading: 3pt, spacing: 10pt)
#set document(title: "Cover Letter")

#let name = doc.contact.at("name", default: "")
#let contact = ("email", "phone", "location", "linkedin", "github", "website").map(
  key => doc.contact.at(key, default: ""),
).filter(value => value != "")
#block(width: 100%, below: 18pt)[
  #if name != "" { block(below: 5pt, text(size: 17pt, weight: "bold", name)) }
  #if contact.len() > 0 { text(size: 9.5pt, contact.join(" | ")) }
]
#let recipient = ("name", "title", "company", "address", "location").map(
  key => doc.recipient.at(key, default: ""),
).filter(value => value != "")
#if recipient.len() > 0 { block(below: 14pt, recipient.map(text).join(linebreak())) }
#text(doc.salutation)

#for paragraph in doc.paragraphs { par(text(paragraph.text)) }

#block(above: 12pt)[
  #text(doc.signoff)
  #if name != "" { linebreak(); text(name) }
]
#block(height: 0pt, above: 0pt, below: 0pt)[#context {
  let pos = here().position()
  [#metadata((page: pos.page, y: pos.y.pt(), bottom: page-height-pt - margin-pt,
              usable: page-height-pt - 2 * margin-pt, line_pitch: line-pitch-pt)) <cl-end>]
}]
