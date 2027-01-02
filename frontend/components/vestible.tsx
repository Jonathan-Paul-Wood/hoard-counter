"use client";

import { useState } from "react";
import { TransactionEditor } from "./editors";
import { AddButton } from "./ui";

export function Vestible() {
  const [adding, setAdding] = useState(false);
  return (
    <section className="vestible">
      <header>
        <h1>Gather and Grow with Peace of Mind</h1>
        <AddButton onClick={() => setAdding(true)}>Add transaction</AddButton>
      </header>
      <CaveEntrance />
      {adding && <TransactionEditor onClose={() => setAdding(false)} />}
    </section>
  );
}

function CaveEntrance() {
  return (
    <svg
      viewBox="0 0 960 520"
      role="img"
      aria-label="Scattered gold coins lead into a vast cave"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <defs>
        <g id="vestible-coin" fill="#534f35" stroke="#ead29a" strokeWidth="1.6">
          <path d="M-15 0v5c0 7 30 7 30 0V0" />
          <ellipse rx="15" ry="5" fill="#ae9257" />
          <ellipse rx="10" ry="2.5" strokeWidth="1" />
          <path d="M-9 5v3m4-2v3m4-3v3" strokeWidth="1" />
        </g>
      </defs>
      <path fill="#274b36" d="M0 0h960v520H0z" />
      <g stroke="#829e82" strokeWidth="1.6">
        <path
          fill="#214531"
          d="M91 403 123 208 241 75 403 34 643 54 769 91 870 258 907 411Z"
        />
        <path
          fill="#193c2d"
          d="M181 402 209 263 254 208 280 128 370 94 468 116 550 73 673 120 734 205 797 251 831 404Z"
        />
        <path
          stroke="#54785e"
          d="m244 388 40-104 43-32 33-71 72-18 50 16 54-37 72 21 48 77 54 45 51 111M327 252l-8 42m289-131-9 26 32 53m-199-79-21 29"
        />
        <path
          fill="#143528"
          stroke="#486c56"
          d="M344 401q10-85 57-110l18-42 71-27 76 22 46 87 46 68"
        />
        <path
          fill="#214531"
          d="m0 385 174-17 166 17 130-10 197 9 140-14 153 16v134H0"
        />
        <path d="m202 414 88-6 64 5m-28-17 63 1m143-7 119 7m-36 31 106-7 39 2m-552 40 108-12m-29 38 107-6m157 10 123-7m-233-58 28-1m-5 41 87-5" />
      </g>
      <g stroke="#c0d2b4" strokeWidth="2" fill="#274b36">
        <path d="M-4 359 42 261 59 149 102 251 129 171 148 117 187 83 211 205 226 170 238 89 292 64 323 109 340 53 397 39 447 62 471 131 489 69 571 39 606 52 622 88 638 60 698 82 722 169 739 129 748 109 788 145 805 248 834 288 855 184 896 239 922 346 965 368V-5H-4Z" />
        <path d="M-5 497 21 366 64 276 87 315 97 378 137 409 151 348 179 301 196 353 203 406 247 434 265 399 278 376 296 433 323 463 232 478 184 521H-5ZM965 509 916 381 888 339 864 401 819 434 801 350 778 306 758 365 752 417 722 441 693 406 683 454 633 473 761 492 785 524H965Z" />
      </g>
      <g stroke="#93af90" strokeWidth="1.6">
        <path d="m0 105 56-46 86-15 42-46M56 59l3 90 23-57 20 159m27-80 11-108 47 20 8-31 67-27 30 39m-105 19 26 28-2 94m2-94 25-22m85 20-4-73 38-36m40 39 17-21 65 12 10 39m-42-7 22-10 2 79m100-92 12-39m55 60 40-37 55 10 15 76m-50-27 21 8 3 79m-3-79 20 39m49 16 19-55 48 94-22-132 34-54m-60 92-37-59m64 257 19-54 2-50m41 55 3-117 65-63m-62 63-24-58" />
        <path d="m21 366 42 44 1-134m-1 134 34-32m-34 32-37 83 111-84 20 50 46-53m-46 53 22-158m5 220 13-62 50-25 49-1m-49 1 26 15 5-73m638 5-41 77 13-119m-13 119-56-24-31 35-10-163m10 163-36-52m9 75 27-23 87-11 59 62m-251-66 39-13-8 25" />
      </g>
      <g stroke="#dbcb99" strokeWidth="1.6">
        <path d="M355 425v20m-8-10h16m207-31v15m-5-8h10m65 30v22m-8-11h16M415 280v10m-4-5h8m122-75v10m-4-5h8" />
      </g>
      {[
        [478, 387, 0.37, 4],
        [507, 395, 0.46, -8],
        [457, 405, 0.58, 6],
        [544, 416, 0.68, -6],
        [413, 420, 0.75, -10],
        [490, 433, 0.86, 8],
        [386, 453, 1, 8],
        [586, 445, 1, -8],
        [581, 438, 1, -4],
        [426, 464, 1.12, -10],
        [527, 478, 1.32, 4],
        [365, 491, 1.4, -5],
        [614, 493, 1.46, 8],
        [611, 483, 1.46, 4],
        [615, 473, 1.46, 1],
      ].map(([x, y, scale, angle]) => (
        <use
          key={x}
          href="#vestible-coin"
          transform={`translate(${x} ${y}) rotate(${angle}) scale(${scale})`}
        />
      ))}
    </svg>
  );
}
