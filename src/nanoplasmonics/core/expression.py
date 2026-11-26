"""Safe evaluation of user-defined spectral formulas.

Formulas are parsed with Python's ``ast`` module and compiled into a small
tree of whitelisted operations. Nothing is ever passed to ``eval``; names,
attribute access, subscripts, comparisons, lambdas etc. are rejected.

Besides numerical evaluation the tree supports

* dimensional analysis (counts / seconds) with warnings for physically
  inconsistent sums and logarithms of dimensional quantities,
* Gaussian error propagation by numerical differentiation,
* rendering as Matplotlib mathtext and as plain text.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Mapping, Optional, Union

import numpy as np

Number = Union[float, np.ndarray]

FUNCTIONS: dict[str, tuple[Callable[[Number], Number], str, str]] = {
    # name: (implementation, mathtext, description)
    "log10": (np.log10, r"\log_{10}", "dekadischer Logarithmus"),
    "ln": (np.log, r"\ln", "natürlicher Logarithmus"),
    "exp": (np.exp, r"\exp", "Exponentialfunktion"),
    "sqrt": (np.sqrt, r"\sqrt", "Quadratwurzel"),
    "abs": (np.abs, r"\mathrm{abs}", "Betrag"),
}

#: characters users commonly type or paste, mapped to Python operators
_NORMALIZE = str.maketrans({"−": "-", "–": "-", "·": "*", "×": "*", "÷": "/", ",": ".",
                            "λ": "lam"})
_VARIABLE_TEX = {"lam": r"\lambda", "D": r"D_S"}


class ExpressionError(ValueError):
    """Raised for syntax errors and forbidden constructs (German message)."""


@dataclass(frozen=True)
class Dimension:
    """Physical dimension counts^c * s^t plus bookkeeping of raw exposures."""

    counts: Fraction = Fraction(0)
    time: Fraction = Fraction(0)
    #: exposure times (s) of raw count terms that were not divided by a time
    raw_exposures: frozenset = frozenset()

    def same_unit(self, other: "Dimension") -> bool:
        return self.counts == other.counts and self.time == other.time

    def unit_text(self) -> str:
        if self.counts == 0 and self.time == 0:
            return "dimensionslos"
        parts = []
        for name, power in (("Zählwerte", self.counts), ("s", self.time)):
            if power == 1:
                parts.append(name)
            elif power != 0:
                parts.append(f"{name}^{power}")
        text = "·".join(parts)
        return text.replace("Zählwerte·s^-1", "Zählwerte/s")


DIMENSIONLESS = Dimension()


@dataclass
class Analysis:
    """Result of the dimensional analysis of a formula."""

    dimension: Dimension = DIMENSIONLESS
    warnings: list[str] = field(default_factory=list)


class _Node:
    def eval(self, env: Mapping[str, Number]) -> Number:
        raise NotImplementedError

    def dim(self, dims: Mapping[str, Dimension], out: Analysis) -> Dimension:
        raise NotImplementedError

    def tex(self, parent: int = 0) -> str:
        raise NotImplementedError

    def text(self, parent: int = 0) -> str:
        raise NotImplementedError


@dataclass
class _Const(_Node):
    value: float

    def eval(self, env): return self.value
    def dim(self, dims, out): return DIMENSIONLESS

    def _fmt(self) -> str:
        return f"{self.value:g}".replace(".", "{,}")

    def tex(self, parent=0): return self._fmt()
    def text(self, parent=0): return f"{self.value:g}".replace(".", ",")


@dataclass
class _Var(_Node):
    name: str

    def eval(self, env):
        return env[self.name]

    def dim(self, dims, out):
        return dims.get(self.name, DIMENSIONLESS)

    def tex(self, parent=0):
        if self.name in _VARIABLE_TEX:
            return _VARIABLE_TEX[self.name]
        if "_" in self.name:
            head, tail = self.name.split("_", 1)
            return f"{head}_{{\\mathrm{{{tail}}}}}"
        return self.name

    def text(self, parent=0):
        return "λ" if self.name == "lam" else self.name


_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "neg": 3, "**": 4}


@dataclass
class _Binary(_Node):
    op: str
    left: _Node
    right: _Node

    def eval(self, env):
        a, b = self.left.eval(env), self.right.eval(env)
        if self.op == "+":
            return a + b
        if self.op == "-":
            return a - b
        if self.op == "*":
            return a * b
        if self.op == "/":
            return np.true_divide(a, b)
        return np.power(a, b)

    def dim(self, dims, out):
        a, b = self.left.dim(dims, out), self.right.dim(dims, out)
        if self.op in "+-":
            if not a.same_unit(b):
                out.warnings.append(
                    f"„{self.text()}“ verknüpft unterschiedliche Einheiten "
                    f"({a.unit_text()} und {b.unit_text()}).")
            elif (a.counts != 0 and a.raw_exposures and b.raw_exposures
                  and a.raw_exposures != b.raw_exposures):
                times = sorted(a.raw_exposures | b.raw_exposures)
                out.warnings.append(
                    f"„{self.text()}“ verrechnet Zählwerte mit unterschiedlicher "
                    "Belichtungszeit (" + ", ".join(f"{t:g} s" for t in times) + ") ohne "
                    "Zeitnormierung.")
            return Dimension(a.counts, a.time, a.raw_exposures | b.raw_exposures)
        if self.op == "*":
            return _combine(a, b, 1)
        if self.op == "/":
            return _combine(a, b, -1)
        if not b.same_unit(DIMENSIONLESS):
            out.warnings.append(f"Der Exponent in „{self.text()}“ ist nicht dimensionslos.")
        if isinstance(self.right, _Const):
            power = Fraction(self.right.value).limit_denominator(64)
            return Dimension(a.counts * power, a.time * power, a.raw_exposures)
        if not a.same_unit(DIMENSIONLESS):
            out.warnings.append(f"Die Basis in „{self.text()}“ ist nicht dimensionslos.")
        return Dimension(raw_exposures=a.raw_exposures)

    def tex(self, parent=0):
        mine = _PRECEDENCE[self.op]
        if self.op == "/":
            return rf"\frac{{{self.left.tex()}}}{{{self.right.tex()}}}"
        if self.op == "**":
            body = f"{self.left.tex(mine + 1)}^{{{self.right.tex()}}}"
        elif self.op == "*":
            body = rf"{self.left.tex(mine)} \cdot {self.right.tex(mine + 1)}"
        else:
            body = f"{self.left.tex(mine)} {self.op} {self.right.tex(mine + 1)}"
        return rf"\left({body}\right)" if mine < parent else body

    def text(self, parent=0):
        mine = _PRECEDENCE[self.op]
        symbol = {"-": "−", "*": "·", "**": "^"}.get(self.op, self.op)
        pad = "" if self.op == "**" else " "
        right_level = mine + (0 if self.op == "**" else 1)
        body = f"{self.left.text(mine + (1 if self.op == '**' else 0))}{pad}{symbol}{pad}" \
               f"{self.right.text(right_level)}"
        return f"({body})" if mine < parent else body


def _combine(a: Dimension, b: Dimension, sign: int) -> Dimension:
    counts, time = a.counts + sign * b.counts, a.time + sign * b.time
    raw = a.raw_exposures | b.raw_exposures
    # A count term divided by its exposure time has become a rate.
    if counts != 0 and time == -counts:
        raw = frozenset()
    return Dimension(counts, time, raw)


@dataclass
class _Negate(_Node):
    operand: _Node

    def eval(self, env): return -self.operand.eval(env)
    def dim(self, dims, out): return self.operand.dim(dims, out)

    def tex(self, parent=0):
        body = f"-{self.operand.tex(_PRECEDENCE['neg'])}"
        return rf"\left({body}\right)" if parent > _PRECEDENCE["neg"] else body

    def text(self, parent=0):
        body = f"−{self.operand.text(_PRECEDENCE['neg'])}"
        return f"({body})" if parent > _PRECEDENCE["neg"] else body


@dataclass
class _Call(_Node):
    name: str
    arg: _Node

    def eval(self, env):
        return FUNCTIONS[self.name][0](self.arg.eval(env))

    def dim(self, dims, out):
        inner = self.arg.dim(dims, out)
        if self.name in ("log10", "ln", "exp"):
            if not inner.same_unit(DIMENSIONLESS):
                out.warnings.append(
                    f"{self.name}() erwartet eine dimensionslose Größe, erhält aber "
                    f"{inner.unit_text()}. Das Ergebnis hängt von der Einheitenwahl ab.")
            return Dimension(raw_exposures=inner.raw_exposures)
        if self.name == "sqrt":
            return Dimension(inner.counts / 2, inner.time / 2, inner.raw_exposures)
        return inner

    def tex(self, parent=0):
        if self.name == "sqrt":
            return rf"\sqrt{{{self.arg.tex()}}}"
        if self.name == "abs":
            return rf"\left|{self.arg.tex()}\right|"
        return rf"{FUNCTIONS[self.name][1]}\left({self.arg.tex()}\right)"

    def text(self, parent=0):
        return f"{self.name}({self.arg.text()})"


_BINARY_OPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "**",
               ast.BitXor: "**"}


class Expression:
    """A parsed, validated formula."""

    def __init__(self, source: str, allowed_names: Optional[set[str]] = None) -> None:
        self.source = source.strip()
        if not self.source:
            raise ExpressionError("Die Formel ist leer.")
        if len(self.source) > 500:
            raise ExpressionError("Die Formel ist zu lang (höchstens 500 Zeichen).")
        normalized = self.source.translate(_NORMALIZE)
        try:
            tree = ast.parse(normalized, mode="eval")
        except SyntaxError as exc:
            raise ExpressionError(f"Syntaxfehler in der Formel: {exc.msg}.") from exc
        self.names: set[str] = set()
        self._allowed = allowed_names
        self._root = self._convert(tree.body, 0)

    def _convert(self, node: ast.AST, depth: int) -> _Node:
        if depth > 40:
            raise ExpressionError("Die Formel ist zu tief verschachtelt.")
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ExpressionError("In Formeln sind nur Zahlen erlaubt.")
            return _Const(float(node.value))
        if isinstance(node, ast.Name):
            if node.id in FUNCTIONS:
                raise ExpressionError(f"„{node.id}“ ist eine Funktion und benötigt Klammern.")
            if self._allowed is not None and node.id not in self._allowed:
                raise ExpressionError(
                    f"Unbekannte Größe „{node.id}“. Erlaubt: "
                    + ", ".join(sorted(self._allowed)) + ".")
            self.names.add(node.id)
            return _Var(node.id)
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
            return _Binary(_BINARY_OPS[type(node.op)], self._convert(node.left, depth + 1),
                           self._convert(node.right, depth + 1))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            operand = self._convert(node.operand, depth + 1)
            return _Negate(operand) if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                name = getattr(node.func, "id", "?")
                hint = " Bitte log10() oder ln() verwenden." if name == "log" else ""
                raise ExpressionError(
                    f"Unbekannte Funktion „{name}“.{hint} Erlaubt: "
                    + ", ".join(sorted(FUNCTIONS)) + ".")
            if len(node.args) != 1 or node.keywords:
                raise ExpressionError(f"{node.func.id}() erwartet genau ein Argument.")
            return _Call(node.func.id, self._convert(node.args[0], depth + 1))
        raise ExpressionError(
            "Nicht erlaubtes Sprachelement in der Formel. Erlaubt sind Zahlen, die "
            "vordefinierten Größen, + − * / ^, Klammern und die Funktionen "
            + ", ".join(sorted(FUNCTIONS)) + ".")

    def evaluate(self, env: Mapping[str, Number]) -> Number:
        """Evaluate; invalid operations yield NaN/inf and are never clipped."""
        missing = self.names - set(env)
        if missing:
            raise ExpressionError("Fehlende Größen: " + ", ".join(sorted(missing)) + ".")
        with np.errstate(all="ignore"):
            return self._root.eval(env)

    def propagate(self, env: Mapping[str, Number],
                  sigma_groups: list[tuple[tuple[str, ...], np.ndarray]]
                  ) -> Optional[np.ndarray]:
        """First-order (Gaussian) uncertainty of the result.

        ``sigma_groups`` lists (names, sigma): all names of one group refer
        to the *same* measured array (e.g. one dark used as D_S and D_B) and
        are varied together, so that their full correlation is respected.
        Different groups are treated as uncorrelated.
        """
        variance: Number = 0.0
        used = False
        with np.errstate(all="ignore"):
            for names, sigma in sigma_groups:
                active = [n for n in names if n in self.names]
                if not active or sigma is None:
                    continue
                used = True
                value = np.asarray(env[active[0]], dtype=float)
                step = 1e-6 * np.maximum(np.abs(value), 1.0)
                up = self._root.eval({**env, **{n: env[n] + step for n in active}})
                down = self._root.eval({**env, **{n: env[n] - step for n in active}})
                variance = variance + ((up - down) / (2 * step) * sigma) ** 2
        return np.sqrt(variance) if used else None

    def analyze(self, dims: Mapping[str, Dimension]) -> Analysis:
        out = Analysis()
        out.dimension = self._root.dim(dims, out)
        # Remove duplicates while keeping order.
        out.warnings = list(dict.fromkeys(out.warnings))
        return out

    def mathtext(self) -> str:
        return self._root.tex()

    def pretty(self) -> str:
        return self._root.text()
