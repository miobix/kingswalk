import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { UNIT_TEXT } from "../src/About";
import { ko } from "../src/ko";
import { translate } from "../src/i18n";
import { UNIT_NAME } from "../src/names";

// comparison words that sit inside a t(...) call next to the texts but are not texts
const NOT_TEXT = new Set(["thumbnail", "HI", "medium"]);

/** Every string literal inside a t(...) or tr(...) call, found by matching the call's parentheses. */
function used(): Set<string> {
  const out = new Set<string>();
  for (const f of readdirSync("src").filter((n) => /\.tsx?$/.test(n) && n !== "ko.ts")) {
    const src = readFileSync(`src/${f}`, "utf-8");
    for (const m of src.matchAll(/(?<![\w.])(?:t|tr)\(/g)) {
      let depth = 1, i = m.index! + m[0].length, q: string | null = null;
      for (let j = i; j < src.length && depth; j++) {
        const c = src[j];
        if (q) {
          if (c === "\\") j++;
          else if (c === q) {
            out.add(src.slice(i, j));
            q = null;
          }
        } else if (c === '"' || c === "`") {
          q = c;
          i = j + 1;
        } else if (c === "(") depth++;
        else if (c === ")") depth--;
      }
    }
  }
  return new Set([...out].filter((s) => /[A-Za-z]/.test(s) && !NOT_TEXT.has(s) && !s.includes("${")));
}

const holes = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("Korean labels", () => {
  const keys = new Set([...used(), ...Object.values(UNIT_NAME), ...UNIT_TEXT.flatMap(([n, , t]) => [n, t])]);

  it("has an entry for every text the console passes to t()", () => {
    expect([...keys].filter((k) => !(k in ko))).toEqual([]);
  });

  it("has no entry nothing asks for", () => {
    expect(Object.keys(ko).filter((k) => !keys.has(k))).toEqual([]);
  });

  it("keeps each {value} of the English text", () => {
    expect(Object.keys(ko).filter((k) => holes(k).join() !== holes(ko[k]).join())).toEqual([]);
  });
});

describe("translate", () => {
  it("fills values, in English and Korean", () => {
    expect(translate("en")("{n} open alarms", { n: 3 })).toBe("3 open alarms");
    expect(translate("ko")("{n} open alarms", { n: 3 })).toBe("열린 경보 3건");
  });

  it("shows English for a text it does not know", () => {
    expect(translate("ko")("Not in the dictionary {x}", { x: 1 })).toBe("Not in the dictionary 1");
  });
});
