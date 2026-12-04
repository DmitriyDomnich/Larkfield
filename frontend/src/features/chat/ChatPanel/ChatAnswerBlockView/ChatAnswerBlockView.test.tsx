import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChatAnswerBlockView } from "./ChatAnswerBlockView";

const QUOTE = "Client meals are reimbursable up to EUR 80 per person.";

describe("ChatAnswerBlockView", () => {
  it("shows a quote under its clause", () => {
    render(<ChatAnswerBlockView block={{ type: "quote", clause_id: "3.1", quote: QUOTE }} />);

    expect(screen.getByText("Clause 3.1")).toBeInTheDocument();
    expect(screen.getByText(QUOTE).tagName).toBe("BLOCKQUOTE");
  });

  it("shows text without the line breaks around a quote line", () => {
    render(<ChatAnswerBlockView block={{ type: "text", text: "\nThe limit is EUR 80.\n" }} />);

    expect(screen.getByText("The limit is EUR 80.").textContent).toBe("The limit is EUR 80.");
  });

  it("renders nothing for text that is only whitespace", () => {
    const { container } = render(<ChatAnswerBlockView block={{ type: "text", text: "\n\n" }} />);

    expect(container).toBeEmptyDOMElement();
  });
});
