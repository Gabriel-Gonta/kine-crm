import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Pager, Paged } from "../ui/kit";
import { Select, TimeInput } from "../ui/controls";

afterEach(cleanup);

describe("liste déroulante maison", () => {
  it("affiche la valeur, s'ouvre et renvoie le choix comme un select", () => {
    const onChange = vi.fn();
    render(
      <Select value="b" onChange={onChange} aria-label="Kiné">
        <option value="a">Léa</option>
        <option value="b">Hugo</option>
        <option value="c" disabled>Julie</option>
      </Select>,
    );
    const btn = screen.getByRole("combobox", { name: "Kiné" });
    expect(btn.textContent).toContain("Hugo");
    fireEvent.click(btn);
    fireEvent.click(screen.getByRole("option", { name: "Léa" }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ target: { value: "a" } }));
  });
  it("ne choisit pas une option désactivée", () => {
    const onChange = vi.fn();
    render(<Select value="a" onChange={onChange} aria-label="X"><option value="a">A</option><option value="c" disabled>C</option></Select>);
    fireEvent.click(screen.getByRole("combobox"));
    fireEvent.click(screen.getByRole("option", { name: "C" }));
    expect(onChange).not.toHaveBeenCalled();
  });
  it("affiche le texte tel quel, sans l'interpréter comme du HTML", () => {
    render(<Select value="x" aria-label="Y"><option value="x">{"<img src=x onerror=alert(1)>"}</option></Select>);
    expect(document.querySelector("img")).toBeNull();
  });
});

describe("heure tapée au clavier", () => {
  it("comprend 1715 et 9h30", () => {
    const onChange = vi.fn();
    render(<TimeInput value="" onChange={onChange} aria-label="Heure" />);
    const input = screen.getByRole("textbox", { name: "Heure" });
    fireEvent.change(input, { target: { value: "1715" } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ target: { value: "17:15" } }));
    fireEvent.change(input, { target: { value: "9h30" } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ target: { value: "09:30" } }));
  });
});

describe("pagination", () => {
  it("n'affiche que 10 lignes et change de page", () => {
    const items = Array.from({ length: 23 }, (_, i) => `ligne ${i + 1}`);
    render(<Paged items={items}>{(pg) => pg.map((x) => <p key={x}>{x}</p>)}</Paged>);
    expect(screen.getAllByText(/^ligne /)).toHaveLength(10);
    expect(screen.getByText("ligne 1")).toBeTruthy();
    act(() => { fireEvent.click(screen.getByRole("button", { name: "3" })); });
    expect(screen.getAllByText(/^ligne /)).toHaveLength(3);
    expect(screen.getByText("ligne 23")).toBeTruthy();
  });
  it("ne s'affiche pas quand tout tient sur une page", () => {
    const { container } = render(<Pager page={0} total={8} onPage={() => {}} />);
    expect(container.innerHTML).toBe("");
  });
});
