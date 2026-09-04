import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { atomDark } from "react-syntax-highlighter/dist/esm/styles/prism";

interface StudyCodeHighlighterProps {
  language: string;
  code: string;
}

export default function StudyCodeHighlighter({ language, code }: StudyCodeHighlighterProps) {
  return (
    <SyntaxHighlighter
      language={language}
      style={atomDark}
      PreTag="div"
      customStyle={{ margin: 0, padding: "12px 14px", background: "transparent", fontSize: "0.9em" }}
    >
      {code}
    </SyntaxHighlighter>
  );
}
