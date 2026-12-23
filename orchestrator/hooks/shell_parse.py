"""Small POSIX/bash command-line reader for the PreToolUse safety hook.

Splits a command line into simple commands and works out what their words
expand to, so the hook can judge what a command does instead of matching text:
`git commit -m "rm -rf"` is not a deletion, `S=/tmp/x; rm -rf "$S/out"` is one
with a known target.

It never executes anything. What can't be known statically (command output,
unset variables, `read`) becomes the UNKNOWN marker inside the expanded word.
Of the comments it keeps the reasons in `# ask user: reason` (Scope.reason).
Not a full shell: unusual syntax may be read loosely, and text it can't
tokenize raises ShellSyntaxError so the caller can fall back.
"""

from __future__ import annotations  # runs on whatever python3 the agent has

import os
import re

# Private-use characters that can't appear in real commands.
UNKNOWN = "\ue000"  # an expansion whose value isn't known
SPLIT = "\ue001"    # word split inside an unquoted expansion
_GLOBS = {"*": "\ue010", "?": "\ue011", "[": "\ue012", "{": "\ue013"}
GLOB_CHARS = "".join(_GLOBS.values())
_TO_GLOB = str.maketrans(_GLOBS)
_FROM_GLOB = str.maketrans({v: k for k, v in _GLOBS.items()})
# A part of a path that can be anything: *, ?, [ab], {1..9}, an unknown value.
WILD = re.compile(f"[{UNKNOWN}{_GLOBS['*']}{_GLOBS['?']}]+|{_GLOBS['[']}[^]/]*]?|{_GLOBS['{']}[^}}/]*}}?")

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:[\[\ue012][^\]]*\])?\+?=")
_ASK = re.compile(r"ask(?: the)?[ _-]?user\s*[:：]\s*", re.I)
# ${x} ${x[i]} ${x:-default} ${x:?message} ${x%/}; other forms read as unknown.
_BRACE_VAR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?(?::?[-=](.*)|(:?\?).*|%/)?", re.S)
_OPERATORS = (";;&", "&>>", "<<<", "<<-", "&&", "||", ";;", ";&", "|&", "&>",
              ">>", ">|", ">&", "<&", "<>", "<<", ";", "&", "|", "(", ")", "<", ">", "\n")
_REDIRECTS = {"<", ">", ">>", ">|", ">&", "<&", "<>", "&>", "&>>", "<<", "<<-", "<<<"}
_MAX_VALUES = 64
_MAX_DEPTH = 6

# Reserved words that introduce a command; the command itself follows them.
_LEADING = {"if", "then", "elif", "else", "do", "while", "until", "!", "{", "}", "time", "fi", "done", "esac"}
_OPENS = {"if", "while", "until", "for", "case", "select"}
_CLOSES = {"fi", "done", "esac"}
# A `cd` to a directory that isn't there counts as one that fails, see Scope._cd.
_RARELY_FAIL = {"cd", "pushd", "echo", "printf", "export", "local", "declare", "set", "unset", "source", ".", "mkdir", "true", ":"}


class ShellSyntaxError(ValueError):
    pass


def show(text: str) -> str:
    """An expanded word as it should appear in a message."""
    return text.translate(_FROM_GLOB).replace(UNKNOWN, "$?").replace(SPLIT, " ")


def unquoted(text: str) -> str:
    """Text as it is in an expanded word if it isn't quoted: with glob markers."""
    return text.translate(_TO_GLOB)


def _braces(word: str) -> list:
    """a{b,c}d -> abd, acd (unquoted braces only). A sequence like {1..9} has no
    comma and stays a glob."""
    start = word.find(_GLOBS["{"])
    if start < 0:
        return [word]
    depth, cuts = 0, [start]
    for index in range(start, len(word)):
        depth += (word[index] == _GLOBS["{"]) - (word[index] == "}")
        if word[index] == "," and depth == 1:
            cuts.append(index)
        elif depth == 0:
            if len(cuts) > 1:
                cuts.append(index)
                words = [w for a, b in zip(cuts, cuts[1:])
                         for w in _braces(word[:start] + word[a + 1:b] + word[index + 1:])]
                return words if len(words) <= _MAX_VALUES else [UNKNOWN]
            break
    return [word]


def reasons_in(text: str) -> list:
    """The reasons in the `# ask user: ...` lines of a text that isn't read as a shell script."""
    marks = (_ASK.match(line.strip().lstrip("#").strip()) for line in text.splitlines() if line.lstrip().startswith("#"))
    return [mark.string[mark.end():] for mark in marks if mark]


# ---------------------------------------------------------------------------
# Tokenizer
#
# Tokens: ("op", text), ("word", parts) and ("note", text) for a comment.  Parts:
#   ("s", text, quoted)            literal text
#   ("v", name, default, quoted)   variable; default = parts of ${x:-default},
#                                  False for ${x:?}
#   ("c", tokens)                  command or process substitution
#   ("l", tokens)                  array literal
#   ("u",)                         anything else that expands to unknown text
# A heredoc is ("op", "<<") followed by ("body", text).
# ---------------------------------------------------------------------------

class _Tokenizer:
    def __init__(self, text: str, pos: int = 0, nested: bool = False):
        self.text, self.pos, self.nested = text, pos, nested
        self.tokens: list = []
        self._heredocs: list = []

    def run(self) -> list:
        text, depth, in_case = self.text, 0, 0
        while self.pos < len(text):
            ch = text[self.pos]
            if ch in " \t\r":
                self.pos += 1
            elif text.startswith("\\\n", self.pos):
                self.pos += 2
            elif ch == "#":
                end = text.find("\n", self.pos)
                end = len(text) if end < 0 else end
                self.tokens.append(("note", text[self.pos + 1:end].strip()))
                self.pos = end
            elif ch in "<>" and text[self.pos + 1:self.pos + 2] == "(":
                self._word()
            elif ch in ";&|()<>\n":
                op = next(o for o in _OPERATORS if text.startswith(o, self.pos))
                if op == ")" and self.nested and depth == 0 and not in_case:
                    self.pos += 1
                    return self.tokens
                depth += (op == "(") - (op == ")" and depth > 0)
                self.pos += len(op)
                self.tokens.append(("op", op))
                if op in ("<<", "<<-"):
                    self._heredoc_start(strip=op == "<<-")
                elif op == "\n":
                    self._heredoc_bodies()
            else:
                self._word()
                last = self.tokens[-1]
                in_case += (last == ("word", [("s", "case", False)])) - (
                    last == ("word", [("s", "esac", False)]) and in_case > 0)
        if self.nested:
            raise ShellSyntaxError("unterminated substitution")
        self._heredoc_bodies()
        return self.tokens

    def _heredoc_start(self, strip: bool):
        while self.text[self.pos:self.pos + 1] in (" ", "\t"):
            self.pos += 1
        self._word()
        kind, parts = self.tokens.pop()
        delimiter = "".join(p[1] for p in parts if p[0] == "s").translate(_FROM_GLOB)
        token = ["body", ""]
        self.tokens.append(token)
        self._heredocs.append((delimiter, strip, token))

    def _heredoc_bodies(self):
        for delimiter, strip, token in self._heredocs:
            lines = []
            while self.pos < len(self.text):
                end = self.text.find("\n", self.pos)
                end = len(self.text) if end < 0 else end
                line = self.text[self.pos:end]
                self.pos = min(end + 1, len(self.text))
                if (line.lstrip("\t") if strip else line) == delimiter:
                    break
                lines.append(line)
            token[1] = "\n".join(lines)
        self._heredocs = []

    def _word(self):
        text, parts, start = self.text, [], self.pos
        while self.pos < len(text):
            ch = text[self.pos]
            if ch == "'":
                end = text.find("'", self.pos + 1)
                if end < 0:
                    raise ShellSyntaxError("unterminated single quote")
                parts.append(("s", text[self.pos + 1:end], True))
                self.pos = end + 1
            elif ch == '"':
                self.pos += 1
                self._double_quoted(parts)
            elif ch == "\\":
                if text[self.pos + 1:self.pos + 2] != "\n":
                    parts.append(("s", text[self.pos + 1:self.pos + 2], True))
                self.pos += 2
            elif ch in "$`":
                self._dollar(parts, quoted=False)
            elif ch in "<>" and self.pos == start and text[self.pos + 1:self.pos + 2] == "(":
                self.pos += 2
                parts.append(("c", self._nested()))
            elif ch == "(" and len(parts) == 1 and parts[0][0] == "s" and _ASSIGN.fullmatch(parts[0][1]):
                self.pos += 1
                parts.append(("l", self._nested()))
            elif ch in " \t\r\n;&|()<>":
                break
            elif ch == "~" and (not parts or (len(parts) == 1 and _ASSIGN.fullmatch(str(parts[0][1])))):
                self.pos += 1
                follows = text[self.pos:self.pos + 1]
                parts.append(("v", "HOME", None, True) if follows in ("", "/") or follows in " \t\r\n;&|()<>" else ("u",))
            else:
                end = self.pos + 1
                while end < len(text) and text[end] not in "'\"\\$`~ \t\r\n;&|()<>":
                    end += 1
                parts.append(("s", text[self.pos:end].translate(_TO_GLOB), False))
                self.pos = end
        # Merge neighbouring literals so "A=" + "b" reads as one assignment.
        merged: list = []
        for part in parts:
            if merged and part[0] == "s" and merged[-1][0] == "s" and part[2] == merged[-1][2]:
                merged[-1] = ("s", merged[-1][1] + part[1], part[2])
            else:
                merged.append(part)
        self.tokens.append(("word", merged))

    def _double_quoted(self, parts: list):
        text, literal = self.text, []

        def flush():
            parts.append(("s", "".join(literal), True))
            literal.clear()

        while self.pos < len(text):
            ch = text[self.pos]
            if ch == '"':
                self.pos += 1
                flush()
                return
            if ch == "\\":
                nxt = text[self.pos + 1:self.pos + 2]
                literal.append("" if nxt == "\n" else nxt if nxt in '"\\$`' else "\\" + nxt)
                self.pos += 2
            elif ch in "$`":
                flush()
                self._dollar(parts, quoted=True)
            else:
                literal.append(ch)
                self.pos += 1
        raise ShellSyntaxError("unterminated double quote")

    def _nested(self) -> list:
        inner = _Tokenizer(self.text, self.pos, nested=True)
        tokens = inner.run()
        self.pos = inner.pos
        return tokens

    def _dollar(self, parts: list, quoted: bool):
        text, pos = self.text, self.pos
        if text[pos] == "`":
            end = pos + 1
            while end < len(text) and text[end] != "`":
                end += 2 if text[end] == "\\" else 1
            if end >= len(text):
                raise ShellSyntaxError("unterminated backquote")
            script = re.sub(r"\\([`\\$])", r"\1", text[pos + 1:end])
            parts.append(("c", tokenize(script)))
            self.pos = end + 1
            return
        nxt = text[pos + 1:pos + 2]
        name = _NAME.match(text, pos + 1)
        if text.startswith("$((", pos):
            depth, end = 2, pos + 3
            while end < len(text) and depth:
                depth += (text[end] == "(") - (text[end] == ")")
                end += 1
            parts.append(("u",))
            self.pos = end
        elif nxt == "(":
            self.pos = pos + 2
            parts.append(("c", self._nested()))
        elif nxt == "{":
            depth, end = 1, pos + 2
            while end < len(text) and depth:
                depth += (text[end] == "{") - (text[end] == "}")
                end += 1
            if depth:
                raise ShellSyntaxError("unterminated ${")
            match = _BRACE_VAR.fullmatch(text[pos + 2:end - 1])
            if match:
                default = None
                if match.group(2) is not None:
                    words = [t for t in tokenize(match.group(2)) if t[0] == "word"]
                    default = words[0][1] if words else [("s", "", True)]
                elif match.group(3):
                    default = False
                parts.append(("v", match.group(1), default, quoted))
            else:
                parts.append(("u",))
            self.pos = end
        elif name:
            parts.append(("v", name.group(), None, quoted))
            self.pos = name.end()
        elif nxt == "'" and not quoted:
            end = pos + 2
            while end < len(text) and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            parts.append(("s", text[pos + 2:end], True))
            self.pos = end + 1
        elif nxt == '"' and not quoted:
            self.pos = pos + 1
        elif nxt and nxt in "0123456789@*#?$!-":
            parts.append(("u",))
            self.pos = pos + 2
        else:
            parts.append(("s", "$", True))
            self.pos = pos + 1


def tokenize(text: str) -> list:
    return _Tokenizer(text).run()


# ---------------------------------------------------------------------------
# Evaluation: walk the commands in order, tracking variables and `cd`
# ---------------------------------------------------------------------------

class Command:
    """One simple command. `argv` holds one list of possible values per word."""

    def __init__(self, argv: list, bodies: list, scope: "Scope"):
        self.argv, self.bodies, self.scope = argv, bodies, scope

    @property
    def cwd(self):
        return self.scope.cwd

    def name(self) -> str:
        first = self.argv[0]
        return os.path.basename(first[0]) if len(first) == 1 and UNKNOWN not in first[0] else ""

    def texts(self, start: int = 0) -> list:
        """Every possible word from argv[start:], unquoted expansions split."""
        return [word for values in self.argv[start:] for value in values
                for text in value.split(SPLIT) if text for word in _braces(text)]

    def tail(self, start: int) -> "Command":
        return Command(self.argv[start:], self.bodies, self.scope)


class Scope:
    """Shell state while walking a script. `visit` receives each Command.
    `directories`: where it may be running, likeliest first (None = unknown).
    `remote`: name of the other machine (or container tool) it runs on.
    `reason`: text of the `# ask user: ...` above the command or at the end of
    its line. It holds until the next one, also for commands inside commands."""

    def __init__(self, visit, directories, variables=None, remote="", depth=0, reason=None):
        self.visit, self.directories, self.remote, self.depth = visit, directories, remote, depth
        self.variables = dict(variables or {})
        self.exported: set = set()
        self.reason = reason
        self._reason_open = False  # no command since it began: more comment lines belong to it
        self._nesting = 0
        self._errexit = False
        self._operator = ""  # && or || before the current command
        self._skipped: dict = {}  # where it is if one of them skipped what is behind it: operator -> directories
        self._can_fail = False  # something in this chain
        self._unset: dict = {}  # variables set behind it: name -> the values if it does

    @property
    def cwd(self):
        return self.directories[0]

    def child(self, remote: str = "", process: bool = False) -> "Scope":
        """`process`: another shell, which only gets the exported variables."""
        if remote:
            return Scope(self.visit, [None], {}, remote, self.depth + 1, self.reason)
        variables = {name: values for name, values in self.variables.items()
                     if not process or name in self.exported or name in os.environ}
        child = Scope(self.visit, self.directories, variables, self.remote, self.depth + 1, self.reason)
        child.exported = set(self.exported)
        return child

    def run_text(self, script: str, bodies=()):
        if self.depth <= _MAX_DEPTH:
            self.run(tokenize(script), bodies)

    def run(self, tokens: list, bodies=()):
        """`bodies`: stdin text handed to the first command (ssh host bash <<EOF)."""
        words: list = []
        texts: list = list(bodies)
        stack: list = []
        skip_next = False
        for index, token in enumerate(tokens + [("op", "\n")]):
            kind, value = token[0], token[1]
            if kind == "body":
                texts.append(value)
            elif kind == "note":
                self._note(value)
            elif kind == "word":
                if skip_next:
                    if skip_next == "<<<":
                        texts.extend(show(v) for v in self.expand(value))
                    self._substitutions(value)
                    skip_next = False
                    continue
                plain = value[0][1].translate(_FROM_GLOB) if len(value) == 1 and value[0][0] == "s" and not value[0][2] else None
                following = tokens[index + 1] if index + 1 < len(tokens) else None
                if plain and plain.isdigit() and following and following[0] == "op" and following[1] in _REDIRECTS and words:
                    continue  # file descriptor of a redirection: 2>file
                if not words:
                    self._nesting += (plain in _OPENS) - (plain in _CLOSES)
                    if plain in _LEADING:
                        self._operator, self._can_fail = "", False  # a && { b; c; }: c runs if b does
                        continue
                words.append(value)
            elif value in _REDIRECTS:
                skip_next = value if value not in ("<<", "<<-") else False
            else:
                if words or texts:
                    self._command(words, texts, value)
                    self._reason_open = False
                words, texts, skip_next = [], [], False
                if value == "(":
                    stack.append((self.directories, dict(self.variables), self._skipped))
                    self._operator, self._skipped, self._can_fail = "", {}, False
                elif value != "\n" or not self._operator or tokens[index - 1][0] != "op":
                    self._go_on(value)
                    if value == ")" and stack:
                        self.directories, self.variables, self._skipped = stack.pop()

    def _note(self, text: str):
        mark = _ASK.match(text)
        if mark or self._reason_open:
            lines = [self.reason] if self._reason_open and self.reason else []
            text = text[mark.end():] if mark else text
            self.reason = "\n".join(lines + [text] if re.search(r"\w", text) else lines)
            self._reason_open = True

    # -- one command ---------------------------------------------------------

    def _command(self, words: list, texts: list, operator: str):
        for word in words:
            self._substitutions(word)
        count = 0
        while count < len(words) and self._is_assignment(words[count]):
            count += 1
        if count == len(words):
            for word in words:
                self._assign(word)
            return
        argv = [self.expand(w) for w in words[count:]]
        if len(argv[0]) == 1:  # RM="rm -rf"; $RM x
            argv[:1] = [[w] for w in argv[0][0].split(SPLIT) if w]
        if not argv:
            return
        command = Command(argv, texts, self)
        name, rest = command.name(), words[count + 1:]
        self._can_fail |= name not in _RARELY_FAIL
        if name in ("cd", "pushd"):
            self._cd(command, operator)
        elif name == "set":
            self._errexit |= any(re.match(r"-[a-z]*e", t) for t in command.texts(1))
        elif name in ("export", "declare", "local", "readonly", "typeset"):
            for word in rest:
                if self._is_assignment(word):
                    self._assign(word)
            if name == "export" or any(re.match(r"-[a-zA-Z]*x", text) for text in command.texts(1)):
                self.exported.update(found.group() for found in map(_NAME.match, command.texts(1)) if found)
        elif name in ("read", "mapfile", "readarray"):
            for text in command.texts(1):
                self.variables[text] = [UNKNOWN]
        elif name == "unset":
            for text in command.texts(1):
                self.variables.pop(text, None)
        elif name in ("exit", "return", "break", "continue"):
            if self._skipped:  # cd a || exit
                self.directories = []
        elif name in ("for", "select"):
            texts_after = command.texts(1)
            if texts_after:
                # Glob markers stay: $x is then "some name matching it".
                values = texts_after[2:] if texts_after[1:2] == ["in"] else []
                self.variables[texts_after[0]] = values if 0 < len(values) <= _MAX_VALUES else [UNKNOWN]
        else:
            self.visit(command)

    def _substitutions(self, parts: list):
        for part in parts:
            if part[0] in ("c", "l"):
                if part[0] == "c" and self.depth <= _MAX_DEPTH:
                    self.child().run(part[1])
            elif part[0] == "v" and part[2]:
                self._substitutions(part[2])

    def _go_on(self, operator: str):
        """What && or || skipped, such as a `cd` or an assignment, may have to be
        taken into account from here on. If && skips something, it goes on behind
        the next || or behind the chain, and the other way round."""
        for skipping in {"&&": ["||"], "||": ["&&"]}.get(operator, ["&&", "||"]):
            self.directories = self._any_of(self.directories, self._skipped.pop(skipping, []))
        if operator != self._operator:
            for name, values in self._unset.items():
                self.variables[name] = self._any_of(self.variables.get(name, []), values)
            self._unset = {}
        self._operator = operator if operator in ("&&", "||") else ""
        self._can_fail &= bool(self._operator)

    def _cd(self, command: Command, operator: str):
        """A failed `cd` leaves the shell where it was, and the script goes on there."""
        targets = [a for a in command.argv[1:] if a not in (["-P"], ["-L"], ["--"])]
        values = targets[0] if targets else self._variable("HOME") or [UNKNOWN]
        path, moved, stayed = values[0], [], []
        for directory in self.directories:
            if (len(values) != 1 or path == "-" or any(mark in path for mark in UNKNOWN + SPLIT + GLOB_CHARS)
                    or not (os.path.isabs(path) or directory)):
                moved.append(None)
            else:
                place = os.path.join(directory or "/", path)
                moved.append(os.path.normpath(place))
                if not self.remote and os.path.isdir(place):
                    if not os.path.isdir(moved[-1]):  # link/.. is beside the link, and only if that isn't there, the real one
                        moved[-1] = os.path.realpath(place)
                    continue
            stayed.append(directory)
            self._can_fail |= not self.remote
        chained = operator in ("&&", "||")
        if self.remote and chained or self._errexit and not chained:
            stayed = []  # it can't be seen there whether the directory exists
        if self._operator and not self.remote:
            self._skipped.setdefault(self._operator, []).extend(self.directories)
        if chained:
            failed = operator == "||"
            self._skipped.setdefault(operator, []).extend(moved if failed else stayed)
            self.directories = failed and stayed or moved
        else:
            self.directories = self._any_of(moved, stayed)

    @staticmethod
    def _any_of(*lists) -> list:
        return list(dict.fromkeys(value for values in lists for value in values))[:_MAX_VALUES]

    # -- variables and expansion ---------------------------------------------

    @staticmethod
    def _is_assignment(word: list) -> bool:
        return bool(word) and word[0][0] == "s" and bool(_ASSIGN.match(word[0][1]))

    def _assign(self, word: list):
        match = _ASSIGN.match(word[0][1])
        rest = [("s", word[0][1][match.end():], word[0][2])] + word[1:]
        # x=run[1] isn't a glob. The shell only looks for files when it reads $x without quotes.
        rest = [(part[0], part[1].translate(_FROM_GLOB), *part[2:]) if part[0] == "s" else part for part in rest]
        if len(rest) > 1 and rest[1][0] == "l":
            values = [v for t in rest[1][1] if t[0] == "word" for v in self.expand(t[1])] or [""]
        else:
            values = [v.replace(SPLIT, " ") for v in self.expand(rest)]
        # The markers of `for d in x*` or an array stay, so "$x" is judged as what the glob finds.
        name, appends = match.group(1), match.group().endswith("+=")
        old = self.variables.get(name, [])
        if appends:
            values = [a + b for a in (old or [""]) for b in values]
        elif self._nesting > 0:  # inside if/for/while/case: either value may hold
            values = old + [v for v in values if v not in old]
        elif self._can_fail or self._operator == "||":
            self._unset.setdefault(name, self._variable(name) or [""])
        self.variables[name] = values if len(values) <= _MAX_VALUES else [UNKNOWN]

    def _variable(self, name: str):
        if name in self.variables:
            return self.variables[name]
        if self.remote:
            return [UNKNOWN]
        if name == "PWD":
            return [self.cwd or UNKNOWN]
        # Claude Code sets some CLAUDE_* only for hooks, not for the Bash tool.
        return [os.environ[name]] if name in os.environ and not name.startswith("CLAUDE_") else None

    def expand(self, parts: list) -> list:
        """All values a word can take, with markers for globs and unknowns."""
        results = [""]
        for part in parts:
            kind = part[0]
            if kind == "s":
                values = [part[1]]
            elif kind == "v":
                values = self._variable(part[1])
                if part[2] is not None:  # not for an empty value
                    values = [v for v in values or [] if v] + (self.expand(part[2]) if part[2] and "" in (values or [""]) else [])
                if not values:
                    values = [UNKNOWN]
                if not part[3]:
                    values = [re.sub(r"\s+", SPLIT, v.translate(_TO_GLOB)) for v in values]
            elif kind == "c":
                values = [self._output(part[1])]
            else:
                values = [UNKNOWN]
            if len(results) * len(values) > _MAX_VALUES:
                values = [UNKNOWN]
            results = [a + b for a in results for b in values]
        return results

    def _output(self, tokens: list) -> str:
        """Output of a few path helpers in $(...); UNKNOWN for anything else."""
        words = [t[1] for t in tokens if t[0] == "word"]
        if not words or any(t[0] == "op" and t[1] in ("|", "||", "&&", ";", "(", "\n") for t in tokens):
            return UNKNOWN
        argv = [self.expand(w) for w in words]
        if any(len(a) != 1 for a in argv):
            return UNKNOWN
        name, *args = [a[0] for a in argv]
        paths = [a for a in args if not a.startswith("-")]
        if name == "pwd":
            return self.cwd or UNKNOWN
        if name == "mktemp":
            return "/tmp/mktemp"  # wherever it is, it's new and this command's own
        if len(paths) == 1 and UNKNOWN not in paths[0]:
            if name == "dirname":
                return os.path.dirname(paths[0].rstrip("/")) or "."
            if name == "basename":
                return os.path.basename(paths[0].rstrip("/"))
            if name in ("realpath", "readlink", "echo"):
                return paths[0]
        return UNKNOWN
