"""System-wide index — everything the playbooks pull from sources, searchable by
ANY agent (distinct from per-agent memory). Stored in the same SQLite index.db under
a reserved "__system__" scope, with embeddings when an embedder is installed.

  ai-fact knowledge add <text...> [--space S] [--topic T] [--source S] [--ref R] [--tags T]
  ai-fact knowledge search <query...> [-k N] [--since-days D] [--space S] [--topic T]
  ai-fact knowledge tree            # the knowledge layer: space -> topic -> count
  ai-fact knowledge status

Knowledge layer: --space / --topic file an entry into a MemPalace-like hierarchy
(space = the wing, topic = the room). `tree` and `search --space` browse it.
"""

import json
import sys

from ai_fact import memory, paths

SCOPE = "__system__"


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if not a:
        print(__doc__)
        return
    cmd = a[0]
    rest = a[1:]

    if cmd == "status":
        emb = memory.get_embedder()
        print(f"index db: {paths.db_file()}")
        print(f"embedder: {emb[0] if emb else 'none (recency/keyword)'}")
        return

    if cmd == "tree":
        tree = memory.knowledge_tree(SCOPE)["spaces"]
        if not tree:
            print("(knowledge layer is empty — playbooks fill it as they run)")
            return
        for sp, s in tree.items():
            print(f"{sp}  ({s['count']})")
            for tp, t in s["topics"].items():
                print(f"  └─ {tp}  ({t['count']})")
        return

    if cmd == "add":
        source = ref = tags = space = topic = ""
        text: list[str] = []
        i = 0
        while i < len(rest):
            if rest[i] == "--source":
                source = rest[i + 1]
                i += 2
            elif rest[i] == "--ref":
                ref = rest[i + 1]
                i += 2
            elif rest[i] == "--tags":
                tags = rest[i + 1]
                i += 2
            elif rest[i] == "--space":
                space = rest[i + 1]
                i += 2
            elif rest[i] == "--topic":
                topic = rest[i + 1]
                i += 2
            else:
                text.append(rest[i])
                i += 1
        body = " ".join(text)
        if not body:
            print("nothing to index", file=sys.stderr)
            sys.exit(2)
        meta = {"source": source, "ref": ref, "tags": tags, "space": space, "topic": topic}
        print(json.dumps(memory.remember(SCOPE, body, meta, kind="index")))
        return

    if cmd == "search":
        k, terms = 12, list[str]()
        since: float | None = None
        space_f: str | None = None
        topic_f: str | None = None
        i = 0
        while i < len(rest):
            if rest[i] == "-k":
                k = int(rest[i + 1])
                i += 2
            elif rest[i] == "--since-days":
                since = float(rest[i + 1])
                i += 2
            elif rest[i] == "--space":
                space_f = rest[i + 1]
                i += 2
            elif rest[i] == "--topic":
                topic_f = rest[i + 1]
                i += 2
            else:
                terms.append(rest[i])
                i += 1
        res = memory.recall(SCOPE, " ".join(terms), k=k, since_days=since, space=space_f, topic=topic_f)
        if not res["results"]:
            print("(nothing indexed yet)")
            return
        print(f"# system index ({res['mode']}):")
        for r in res["results"]:
            src = (r["meta"].get("source") or "").strip()
            ref = (r["meta"].get("ref") or "").strip()
            sc = f"{r['score']:.2f} " if r["score"] is not None else ""
            print(f"[{r['at']}] {('<' + src + '> ') if src else ''}{sc}{r['text']}" + (f"  ({ref})" if ref else ""))
        return

    print(f"unknown command: {cmd}", file=sys.stderr)
    sys.exit(2)
