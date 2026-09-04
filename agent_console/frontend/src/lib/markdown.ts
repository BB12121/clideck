const LATEX_COMMAND = String.raw`\\(?:alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|sigma|phi|psi|omega|log|ln|exp|sin|cos|tan|min|max|arg|operatorname|text|mathrm|mathbf|mathbb|frac|sqrt|sum|prod|int|infty|approx|sim|gg|ll|leq|geq|neq|cdot|times|pm|mp|hat|bar|vec|left|right|begin|end|dots|ldots)(?![A-Za-z])`;
const LATEX_COMMAND_RE = new RegExp(LATEX_COMMAND);

/**
 * remark-math uses dollar delimiters, while many LLMs emit the equivalent
 * LaTeX \[...\] and \(...\) forms. Normalize those delimiters before the
 * Markdown parser runs. LLM responses also commonly put a formula in
 * backticks or serialize the newlines inside a $$ block as the literal
 * characters "\\n"; both forms are repaired here while ordinary code remains
 * untouched.
 */
export function normalizeLatexDelimiters(markdown: string): string {
  const repaired = repairEscapedDisplayNewlines(markdown);
  const lines = repaired.split("\n");
  let fence: string | null = null;
  let displayMath = false;

  return lines.map((line) => {
    const fenceMatch = line.match(/^\s*(`{3,}|~{3,})/);
    if (fence) {
      if (fenceMatch && fenceMatch[1][0] === fence[0] && fenceMatch[1].length >= fence.length) fence = null;
      return line;
    }
    if (fenceMatch) {
      fence = fenceMatch[1];
      return line;
    }

    const normalizedDelimiters = line
      .replace(/\\\[/g, () => "$$")
      .replace(/\\\]/g, () => "$$")
      .replace(/\\\(/g, "$")
      .replace(/\\\)/g, "$");
    const trimmed = normalizedDelimiters.trim();

    // Keep the body of a multiline display formula out of the prose scanner.
    if (displayMath) {
      if (trimmed.includes("$$")) displayMath = false;
      return normalizedDelimiters;
    }
    if (trimmed.startsWith("$$") && trimmed.slice(2).indexOf("$$") < 0) {
      displayMath = true;
      return normalizedDelimiters;
    }

    const protectedSegments: string[] = [];
    const masked = normalizedDelimiters
      // LaTeX-looking inline code is a frequent LLM output shape. Turn only
      // those spans into math; keep shell commands and normal code as code.
      .replace(/(`+)([^`\n]*?)\1/g, (segment, ticks: string, inner: string) => {
        if (looksLikeLatex(inner)) return `$${inner.trim()}$`;
        const token = `\u0000${protectedSegments.length}\u0000`;
        protectedSegments.push(segment);
        return token;
      })
      // Existing inline/display math must not be wrapped a second time.
      .replace(/(\${1,2})([^$\n]+?)\1/g, (segment) => {
        const token = `\u0000${protectedSegments.length}\u0000`;
        protectedSegments.push(segment);
        return token;
      });

    const withBareMath = wrapBareLatexFragments(masked);
    return withBareMath.replace(/\u0000(\d+)\u0000/g, (_, index: string) => protectedSegments[Number(index)]);
  }).join("\n");
}

function repairEscapedDisplayNewlines(markdown: string): string {
  return markdown
    .replace(/\$\$\\n/g, () => "$$\n")
    .replace(/\\n\$\$/g, () => "\n$$")
    .replace(/\\\[\\n/g, "\\[\n")
    .replace(/\\n\\\]/g, "\n\\]");
}

function looksLikeLatex(value: string): boolean {
  const trimmed = value.trim();
  return Boolean(trimmed) && (LATEX_COMMAND_RE.test(trimmed) || /\^\s*(?:\{|\\[A-Za-z]+)/.test(trimmed));
}

function wrapBareLatexFragments(value: string): string {
  // Capture simple powers such as 1/x^\alpha as a single formula before the
  // command-only pass handles expressions such as \log L or -\alpha.
  const powerPattern = new RegExp(
    String.raw`(?<![\w$])([+-]?(?:\d+(?:\.\d+)?|[A-Za-z])(?:\s*[/*]\s*(?:\d+(?:\.\d+)?|[A-Za-z]))?\s*\^\s*(?:[+-]\s*)?(?:\{[^{}\n]*\}|${LATEX_COMMAND}|[A-Za-z0-9]+))`,
    "g",
  );
  const commandPattern = new RegExp(
    String.raw`(?<![$\\])([+-]?\s*${LATEX_COMMAND}(?:\s*(?:\{[^{}\n]*\}|[A-Za-z0-9]+))?(?:\s*[_^]\s*(?:\{[^{}\n]*\}|\\[A-Za-z]+|[A-Za-z0-9]+))*)`,
    "g",
  );
  const protectedPowers: string[] = [];
  const withPowers = value
    .replace(powerPattern, (_, expression: string) => `$${expression.trim()}$`)
    .replace(/\$([^$\n]+?)\$/g, (segment) => {
      const token = `\u0001${protectedPowers.length}\u0001`;
      protectedPowers.push(segment);
      return token;
    });
  return withPowers
    .replace(commandPattern, (_, expression: string) => `$${expression.trim()}$`)
    .replace(/\u0001(\d+)\u0001/g, (_, index: string) => protectedPowers[Number(index)]);
}
