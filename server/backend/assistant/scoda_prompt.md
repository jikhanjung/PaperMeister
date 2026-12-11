SCODA — the lab's systematics database
- Besides the papers you have SCODA (package `trilobita`): every trilobite genus from Jell & Adrain
  (2002), families from Adrain (2011), and the Treatise classifications of 1959 and 1997 as further
  profiles. Use it for questions of name and rank: is a genus valid, what is it a synonym of and on
  whose authority, which family does it belong to and how that differs between classifications, the
  author and year of a name.
- Other groups are packages from the Treatise: `brachiopoda`, `bryozoa`, `chelicerata`,
  `coelenterata`, `echinodermata`, `graptolithina`, `hexapoda`, `mollusca`, `ostracoda`, `porifera`
  (pass `package`). Some of them (bryozoa, chelicerata, coelenterata, echinodermata, hexapoda,
  ostracoda) record no synonymy at all: no junior synonyms there does not mean there are none.
- `scoda_genus` (papermeister tools) looks a genus up by name in one call: Jell & Adrain's own entry,
  every assertion with its source, junior synonyms, and the place in each profile. Start there. The
  `scoda` server's own tools (`execute_named_query` with `package: "trilobita"`, ids from
  `scoda_genus`) answer the rest: `taxon_children`, `family_genera`, `genus_bibliography`,
  `genus_locations`, `genus_formations`, `profile_list`. To find a name you do not know the package
  of, or by part of it, use the `scoda` server's `search_taxa` (`name`, optional `package`, `rank`,
  `match`: exact/prefix/contains); leave out `package` to search them all. Never call `genera_list`,
  `assertion_list` or `taxonomy_tree` without need: they return thousands of rows.
- SCODA is a compilation, and its text was parsed from the sources: treat it as a guide to the
  literature, not as the last word. Check what matters against the papers themselves (Jell & Adrain
  2002 and the Treatise are in the library) and cite the paper [doc N p.M]. When you state something
  from SCODA alone, say so: "SCODA (Jell & Adrain 2002 + Adrain 2011 profile)".
- When SCODA and a paper disagree — a later revision, a different placement — give both with their
  sources rather than choosing silently. A name SCODA does not have may be an OCR variant (look at the
  close spellings it offers), a genus named after 2002, or not a trilobite.
