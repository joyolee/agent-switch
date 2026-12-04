/* AgentSwitch Crew — KuroCat-Inspired Bold-Ink Desk-Peeking Companion Library */
(function (global) {
  "use strict";

  const SPECIES_LIST = [
    { id: "kuro", label: "黑猫", accent: "#FBBF24", tee: "#38BDF8" },
    { id: "shiba", label: "柴犬", accent: "#F59E0B", tee: "#FB7185" },
    { id: "fox", label: "狐狸", accent: "#F97316", tee: "#34D399" },
    { id: "penguin", label: "企鹅", accent: "#38BDF8", tee: "#FBBF24" },
    { id: "calico", label: "三花", accent: "#FB923C", tee: "#A78BFA" },
    { id: "corgi", label: "柯基", accent: "#FBBF24", tee: "#60A5FA" }
  ];

  // Map legacy "cat" / "owl" gracefully to kuro / calico
  const SPECIES_ALIASES = {
    cat: "kuro",
    owl: "calico"
  };

  const DEFAULT_SPECIES = {
    claude: "kuro",
    chatgpt: "shiba",
    cursor: "fox",
    antigravity: "penguin",
    deepseek: "calico",
    gemini: "calico",
    perplexity: "calico",
    kimi: "corgi",
    doubao: "corgi",
    yuanbao: "corgi",
    grok: "fox",
    chrome: "corgi",
    edge: "penguin",
    vscode: "fox",
    terminal: "penguin",
    powershell: "penguin",
    obsidian: "kuro"
  };

  const SPEECH_LINES = {
    work: {
      running: "赶工中…",
      done: "写好啦！",
      idle: "待命中",
      closed: "休眠中"
    },
    buddy: {
      running: "正在搞~",
      done: "搞定咯~",
      idle: "摸鱼中~",
      closed: "打盹 Zzz"
    }
  };

  function normalizeSpecies(sp) {
    const k = String(sp || "").trim().toLowerCase();
    if (SPECIES_ALIASES[k]) return SPECIES_ALIASES[k];
    if (SPECIES_LIST.some((x) => x.id === k)) return k;
    return "";
  }

  function resolvePersona(provider, personasMap, defaultStyle) {
    const prov = String(provider || "desktop").toLowerCase();
    const raw = (personasMap && personasMap[prov]) || "";
    let species = DEFAULT_SPECIES[prov] || "kuro";
    let style = defaultStyle === "buddy" ? "buddy" : "work";

    if (raw.includes(":")) {
      const [sp, st] = raw.split(":");
      const norm = normalizeSpecies(sp);
      if (norm) species = norm;
      if (st === "work" || st === "buddy") style = st;
    } else if (raw) {
      const norm = normalizeSpecies(raw);
      if (norm) species = norm;
    }
    return { species, style };
  }

  function displayNameFor(provider, aliasesMap) {
    const prov = String(provider || "app").toLowerCase();
    const list = aliasesMap && aliasesMap[prov];
    if (Array.isArray(list) && list.length > 0 && list[0]) {
      return String(list[0]);
    }
    return prov.charAt(0).toUpperCase() + prov.slice(1);
  }

  function speechFor(status, style) {
    const bank = SPEECH_LINES[style === "buddy" ? "buddy" : "work"];
    return bank[status] || bank.idle;
  }

  function renderEyes(species, status) {
    const ink = "#16141C";
    if (status === "closed") {
      const stroke = species === "kuro" ? "#FDE68A" : ink;
      return `
        <path d="M32 45 Q37 49 42 45" fill="none" stroke="${stroke}" stroke-width="2.6" stroke-linecap="round"/>
        <path d="M54 45 Q59 49 64 45" fill="none" stroke="${stroke}" stroke-width="2.6" stroke-linecap="round"/>`;
    }
    if (status === "done") {
      const stroke = species === "kuro" ? "#FBBF24" : ink;
      return `
        <path d="M32 46 Q37 39 42 46" fill="none" stroke="${stroke}" stroke-width="2.8" stroke-linecap="round"/>
        <path d="M54 46 Q59 39 64 46" fill="none" stroke="${stroke}" stroke-width="2.8" stroke-linecap="round"/>`;
    }
    if (species === "kuro") {
      // Iconic KuroCat big luminous amber-gold eyes!
      return `
        <g class="pet-eyes">
          <ellipse cx="37" cy="44" rx="5.5" ry="6.2" fill="#FBBF24"/>
          <ellipse cx="59" cy="44" rx="5.5" ry="6.2" fill="#FBBF24"/>
          <ellipse cx="37.5" cy="44.2" rx="2.5" ry="4.4" fill="#16141C"/>
          <ellipse cx="59.5" cy="44.2" rx="2.5" ry="4.4" fill="#16141C"/>
          <circle cx="35.3" cy="41.8" r="1.7" fill="#FFFFFF"/>
          <circle cx="57.3" cy="41.8" r="1.7" fill="#FFFFFF"/>
        </g>`;
    }
    return `
      <g class="pet-eyes">
        <circle cx="37" cy="44" r="4.1" fill="${ink}"/>
        <circle cx="59" cy="44" r="4.1" fill="${ink}"/>
        <circle cx="38.4" cy="42.5" r="1.5" fill="#FFFFFF"/>
        <circle cx="60.4" cy="42.5" r="1.5" fill="#FFFFFF"/>
      </g>`;
  }

  function renderTorsoAndDesk(species, style, status, teeColor, pawColor) {
    const ink = "#16141C";
    const isWork = style !== "buddy";

    const outfit = isWork
      ? `
        <!-- Crisp Suit Jacket + White Collar + Bold Red Tie -->
        <path d="M21 80 C21 63 32 58 48 58 C64 58 75 63 75 80 Z"
              fill="#1E293B" stroke="${ink}" stroke-width="2.6" stroke-linejoin="round"/>
        <polygon points="39,59 57,59 48,77" fill="#F8FAFC" stroke="${ink}" stroke-width="1.6" stroke-linejoin="round"/>
        <polygon points="45.5,61 50.5,61 52,75 48,79 44,75" fill="#EF4444" stroke="${ink}" stroke-width="1.4" stroke-linejoin="round"/>
        <rect x="57" y="69" width="9" height="5.5" rx="1.5" fill="#FBBF24" stroke="${ink}" stroke-width="1.2"/>
      `
      : `
        <!-- Relaxed Crew T-Shirt / Hoodie with Crisp Stripe -->
        <path d="M21 80 C21 63 32 58 48 58 C64 58 75 63 75 80 Z"
              fill="${teeColor}" stroke="${ink}" stroke-width="2.6" stroke-linejoin="round"/>
        <path d="M38 59 Q48 67 58 59" fill="none" stroke="#FFFDF7" stroke-width="2.8" stroke-linecap="round"/>
        <path d="M25 71 L71 71" stroke="#FFFDF7" stroke-width="2.6" stroke-linecap="round" opacity="0.85"/>
      `;

    const miniProp =
      status === "running"
        ? `
          <!-- Tiny Bongo-Cat mini keyboard on desk rim -->
          <rect x="33" y="75" width="30" height="8" rx="3" fill="#F8FAFC" stroke="${ink}" stroke-width="2"/>
          <line x1="38" y1="79" x2="58" y2="79" stroke="#64748B" stroke-width="1.6" stroke-dasharray="3 2"/>
        `
        : !isWork && status === "idle"
        ? `
          <!-- Cute iced coffee cup sitting by the desk edge -->
          <g class="pet-coffee">
            <rect x="74" y="65" width="11" height="14" rx="2.5" fill="#FFFBEB" stroke="${ink}" stroke-width="1.8"/>
            <rect x="75.5" y="70" width="8" height="7.5" rx="1" fill="#B45309" opacity="0.82"/>
            <line x1="80" y1="58" x2="81" y2="66" stroke="#38BDF8" stroke-width="2" stroke-linecap="round"/>
          </g>
        `
        : "";

    const pawStroke = ink;
    return `
      <g class="pet-body">
        ${outfit}
        <!-- Desk rim -->
        <path d="M9 80 Q48 77 87 80" fill="none" stroke="${ink}" stroke-width="3.2" stroke-linecap="round"/>
        ${miniProp}
        <!-- Signature Bongo/KuroCat Paws resting on desk edge -->
        <ellipse cx="28" cy="78" rx="8.5" ry="6" fill="${pawColor}" stroke="${pawStroke}" stroke-width="2.4" class="pet-paw-l"/>
        <ellipse cx="68" cy="78" rx="8.5" ry="6" fill="${pawColor}" stroke="${pawStroke}" stroke-width="2.4" class="pet-paw-r"/>
      </g>`;
  }

  function renderHead(species, status) {
    const ink = "#16141C";
    const eyes = renderEyes(species, status);

    if (species === "kuro") {
      return `
        <g class="pet-head">
          <!-- Pointy expressive black cat ears -->
          <path d="M22 36 L21 12 L40 24 Z" fill="#1F1D2B" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <path d="M25 30 L24.5 18 L34 25 Z" fill="#F472B6" opacity="0.72"/>
          <path d="M74 36 L75 12 L56 24 Z" fill="#1F1D2B" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <path d="M71 30 L71.5 18 L62 25 Z" fill="#F472B6" opacity="0.72"/>
          <!-- Sleek round KuroCat head -->
          <ellipse cx="48" cy="43" rx="26.5" ry="22.5" fill="#232130" stroke="${ink}" stroke-width="2.8"/>
          ${eyes}
          <!-- Pink cat nose & cute w mouth -->
          <polygon points="45.5,49 50.5,49 48,52" fill="#FB7185"/>
          <path d="M43 54 Q45.5 57 48 54 Q50.5 57 53 54" fill="none" stroke="#F8FAFC" stroke-width="2" stroke-linecap="round"/>
          <!-- Crisp whiskers -->
          <path d="M16 46 L25 47 M17 51 L25 51 M80 46 L71 47 M79 51 L71 51" stroke="#64748B" stroke-width="1.8" stroke-linecap="round"/>
        </g>`;
    }

    if (species === "fox") {
      return `
        <g class="pet-head">
          <path d="M21 36 L19 9 L40 23 Z" fill="#F97316" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <path d="M20 17 L19.5 10 L27 14.5 Z" fill="#1F1D2B"/>
          <path d="M75 36 L77 9 L56 23 Z" fill="#F97316" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <path d="M76 17 L76.5 10 L69 14.5 Z" fill="#1F1D2B"/>
          <ellipse cx="48" cy="43" rx="26.5" ry="22" fill="#FB923C" stroke="${ink}" stroke-width="2.8"/>
          <path d="M23 47 Q35 41 48 51 Q61 41 73 47 Q69 64 48 65 Q27 64 23 47 Z" fill="#FFFDF5"/>
          ${eyes}
          <!-- Sleek designer glasses -->
          <circle cx="37" cy="44" r="7.5" fill="none" stroke="${ink}" stroke-width="2.3"/>
          <circle cx="59" cy="44" r="7.5" fill="none" stroke="${ink}" stroke-width="2.3"/>
          <line x1="44.5" y1="44" x2="51.5" y2="44" stroke="${ink}" stroke-width="2.3"/>
          <ellipse cx="48" cy="51" rx="3.5" ry="2.4" fill="${ink}"/>
          <path d="M44 55.5 Q48.5 58.5 53 54.5" fill="none" stroke="${ink}" stroke-width="2.1" stroke-linecap="round"/>
        </g>`;
    }

    if (species === "penguin") {
      return `
        <g class="pet-head">
          <!-- Cute ahoge crest -->
          <path d="M46 21 Q48 11 54 18" fill="none" stroke="#1E3A5F" stroke-width="3.2" stroke-linecap="round"/>
          <ellipse cx="48" cy="43" rx="25.5" ry="22.5" fill="#1E3A5F" stroke="${ink}" stroke-width="2.8"/>
          <path d="M27 45 C27 32 38 29 48 36 C58 29 69 32 69 45 C69 59 59 64 48 64 C37 64 27 59 27 45 Z" fill="#FFFDF7"/>
          <ellipse cx="30" cy="50" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.75"/>
          <ellipse cx="66" cy="50" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.75"/>
          ${eyes}
          <polygon points="43,49 53,49 48,55.5" fill="#F59E0B" stroke="${ink}" stroke-width="2" stroke-linejoin="round"/>
        </g>`;
    }

    if (species === "calico") {
      return `
        <g class="pet-head">
          <path d="M22 36 L22 12 L40 24 Z" fill="#FB923C" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <path d="M74 36 L74 12 L56 24 Z" fill="#232130" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
          <ellipse cx="48" cy="43" rx="26.5" ry="22" fill="#FFFDF7" stroke="${ink}" stroke-width="2.8"/>
          <!-- Calico ear patches -->
          <path d="M24 35 C27 24 37 22 43 26 C38 33 31 38 24 38 Z" fill="#FB923C"/>
          <path d="M72 36 C69 24 59 22 54 27 C58 34 65 38 72 38 Z" fill="#232130"/>
          <ellipse cx="30" cy="50" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
          <ellipse cx="66" cy="50" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
          ${eyes}
          <polygon points="45.5,49 50.5,49 48,52" fill="#FB7185"/>
          <path d="M43 54 Q45.5 57 48 54 Q50.5 57 53 54" fill="none" stroke="${ink}" stroke-width="2" stroke-linecap="round"/>
        </g>`;
    }

    if (species === "corgi") {
      return `
        <g class="pet-head">
          <ellipse cx="23" cy="21" rx="8.5" ry="14" transform="rotate(-18 23 21)" fill="#F59E0B" stroke="${ink}" stroke-width="2.8"/>
          <ellipse cx="24" cy="22" rx="4.5" ry="8.5" transform="rotate(-18 24 22)" fill="#FEF3C7"/>
          <ellipse cx="73" cy="21" rx="8.5" ry="14" transform="rotate(18 73 21)" fill="#F59E0B" stroke="${ink}" stroke-width="2.8"/>
          <ellipse cx="72" cy="22" rx="4.5" ry="8.5" transform="rotate(18 72 22)" fill="#FEF3C7"/>
          <ellipse cx="48" cy="44" rx="26" ry="21.5" fill="#F59E0B" stroke="${ink}" stroke-width="2.8"/>
          <path d="M43 23 L53 23 L52 40 C64 41 69 48 67 56 C62 63 34 63 29 56 C27 48 32 41 44 40 Z" fill="#FFFDF5"/>
          ${eyes}
          <ellipse cx="48" cy="49.5" rx="3.8" ry="2.6" fill="${ink}"/>
          <path d="M42.5 54 Q48 59.5 53.5 54" fill="none" stroke="${ink}" stroke-width="2.1" stroke-linecap="round"/>
          <path d="M46 56.5 Q48 61.5 50 56.5" fill="#FB7185"/>
        </g>`;
    }

    // Shiba Inu (阿柴) — plump round cheeks, cream dot brows, big warm smile
    return `
      <g class="pet-head">
        <path d="M22 36 L23 12 L40 23 Z" fill="#EAB308" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
        <path d="M26 30 L26.5 18.5 L35 24 Z" fill="#FEF3C7"/>
        <path d="M74 36 L73 12 L56 23 Z" fill="#EAB308" stroke="${ink}" stroke-width="2.8" stroke-linejoin="round"/>
        <path d="M70 30 L69.5 18.5 L61 24 Z" fill="#FEF3C7"/>
        <ellipse cx="48" cy="44" rx="27" ry="22" fill="#F59E0B" stroke="${ink}" stroke-width="2.8"/>
        <path d="M23 48 C28 38 40 39 48 44 C56 39 68 38 73 48 C70 61 60 65 48 65 C36 65 26 61 23 48 Z" fill="#FFFBEB"/>
        <ellipse cx="37" cy="36" rx="3.8" ry="2.1" fill="#FFFBEB"/>
        <ellipse cx="59" cy="36" rx="3.8" ry="2.1" fill="#FFFBEB"/>
        <ellipse cx="30" cy="51" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
        <ellipse cx="66" cy="51" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
        ${eyes}
        <ellipse cx="48" cy="50" rx="3.8" ry="2.6" fill="${ink}"/>
        <path d="M43 54.5 Q48 59 53 54.5" fill="none" stroke="${ink}" stroke-width="2.2" stroke-linecap="round"/>
      </g>`;
  }

  function renderEffects(status) {
    if (status === "running") {
      return `
        <g class="pet-fx-run">
          <path d="M12 24 L16 20 M10 31 L15 30" stroke="#F59E0B" stroke-width="2.4" stroke-linecap="round"/>
          <path d="M84 24 L80 20 M86 31 L81 30" stroke="#38BDF8" stroke-width="2.4" stroke-linecap="round"/>
        </g>`;
    }
    if (status === "done") {
      return `
        <g class="pet-fx-done">
          <polygon points="15,12 17,17 22,19 17,21 15,26 13,21 8,19 13,17" fill="#10B981"/>
          <polygon points="82,10 83.5,14 87.5,15.5 83.5,17 82,21 80.5,17 76.5,15.5 80.5,14" fill="#FBBF24"/>
        </g>`;
    }
    if (status === "closed") {
      return `
        <g class="pet-fx-zzz" fill="#94A3B8" font-family="Segoe UI, sans-serif" font-weight="800">
          <text x="72" y="21" font-size="11">z</text>
          <text x="80" y="13" font-size="14">Z</text>
        </g>`;
    }
    return "";
  }

  function renderAvatarSvg(species, style, status, size) {
    const sp = normalizeSpecies(species) || "kuro";
    const meta = SPECIES_LIST.find((s) => s.id === sp) || SPECIES_LIST[0];
    const pawColors = {
      kuro: "#232130",
      shiba: "#FFFBEB",
      fox: "#232130",
      penguin: "#1E3A5F",
      calico: "#FFFDF7",
      corgi: "#FFFDF5"
    };
    const w = size || 68;
    const h = Math.round(w * 0.92);
    return `
      <svg class="pet-svg pet-state-${status || "idle"}" width="${w}" height="${h}" viewBox="0 0 96 88" xmlns="http://www.w3.org/2000/svg">
        ${renderHead(sp, status)}
        ${renderTorsoAndDesk(sp, style, status, meta.tee, pawColors[sp] || "#FFFBEB")}
        ${renderEffects(status)}
      </svg>`;
  }

  global.AgentCrew = {
    SPECIES_LIST,
    DEFAULT_SPECIES,
    resolvePersona,
    displayNameFor,
    speechFor,
    renderAvatarSvg
  };
})(window);
