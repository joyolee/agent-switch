/* AgentSwitch Crew — Vector SVG Cartoon Character & Outfit Library (Work Suit vs Buddy T-Shirt) */
(function (global) {
  "use strict";

  const SPECIES_LIST = [
    { id: "shiba", label: "柴犬", emoji: "🐕", accent: "#F59E0B" },
    { id: "cat", label: "橘猫", emoji: "🐱", accent: "#FB923C" },
    { id: "fox", label: "小狐狸", emoji: "🦊", accent: "#F97316" },
    { id: "penguin", label: "小企鹅", emoji: "🐧", accent: "#38BDF8" },
    { id: "owl", label: "猫头鹰", emoji: "🦉", accent: "#A78BFA" },
    { id: "corgi", label: "小柯基", emoji: "🐶", accent: "#FBBF24" }
  ];

  const DEFAULT_SPECIES = {
    chatgpt: "shiba",
    claude: "cat",
    cursor: "fox",
    antigravity: "penguin",
    deepseek: "owl",
    gemini: "owl",
    perplexity: "owl",
    kimi: "corgi",
    doubao: "corgi",
    yuanbao: "corgi",
    grok: "fox",
    chrome: "corgi",
    edge: "penguin",
    vscode: "fox",
    terminal: "penguin",
    powershell: "penguin",
    obsidian: "owl"
  };

  const SPEECH_LINES = {
    work: {
      running: "老板，全力赶工中…",
      done: "老板，写好啦！请审阅",
      idle: "随时待命，等派活",
      closed: "休眠中 · 点我唤醒"
    },
    buddy: {
      running: "稍等哈，正在帮你搞~",
      done: "搞定咯！快来看看~",
      idle: "喝口咖啡，有事叫我~",
      closed: "打盹中 Zzz · 点我叫醒"
    }
  };

  function resolvePersona(provider, personasMap, defaultStyle) {
    const prov = String(provider || "desktop").toLowerCase();
    const raw = (personasMap && personasMap[prov]) || "";
    let species = DEFAULT_SPECIES[prov] || "shiba";
    let style = defaultStyle === "buddy" ? "buddy" : "work";

    if (raw.includes(":")) {
      const [sp, st] = raw.split(":");
      if (sp && SPECIES_LIST.some((x) => x.id === sp.trim())) species = sp.trim();
      if (st === "work" || st === "buddy") style = st;
    } else if (raw && SPECIES_LIST.some((x) => x.id === raw.trim())) {
      species = raw.trim();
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

  function renderOutfitSvg(style, accent, status) {
    if (style === "buddy") {
      // Casual Crew-Neck T-Shirt + Chest Star + Iced Coffee (idle) or Spark Laptop (running)
      const teeColor = accent || "#38BDF8";
      const prop =
        status === "running"
          ? `<g class="crew-prop-type">
               <rect x="27" y="69" width="34" height="16" rx="4" fill="#1E293B" stroke="#94A3B8" stroke-width="1.5"/>
               <circle cx="44" cy="77" r="2.2" fill="#38BDF8"/>
             </g>`
          : status === "idle"
          ? `<g class="crew-prop-coffee">
               <rect x="64" y="64" width="12" height="15" rx="3" fill="#F8FAFC" stroke="#94A3B8" stroke-width="1.2"/>
               <rect x="65" y="69" width="10" height="8" rx="1.5" fill="#92400E" opacity="0.85"/>
               <line x1="70" y1="57" x2="72" y2="66" stroke="#38BDF8" stroke-width="1.8" stroke-linecap="round"/>
             </g>`
          : "";
      return `
        <g class="crew-outfit-buddy">
          <path d="M22 65 C22 55 31 52 44 52 C57 52 66 55 66 65 L68 84 C68 87 65 88 62 88 L26 88 C23 88 20 87 20 84 Z"
                fill="${teeColor}" stroke="#0F172A" stroke-width="1.8"/>
          <path d="M35 53 Q44 61 53 53" fill="none" stroke="#F8FAFC" stroke-width="2.4" stroke-linecap="round"/>
          <polygon points="44,63 46,68 51,68 47,71 48.5,76 44,73 39.5,76 41,71 37,68 42,68"
                   fill="#FEF08A" opacity="0.95"/>
          <ellipse cx="22" cy="72" rx="5.5" ry="4.5" fill="#FDE68A" stroke="#0F172A" stroke-width="1.4" class="crew-paw-l"/>
          <ellipse cx="66" cy="72" rx="5.5" ry="4.5" fill="#FDE68A" stroke="#0F172A" stroke-width="1.4" class="crew-paw-r"/>
          ${prop}
        </g>`;
    }

    // Work Crew: Tailored Navy Suit + White Shirt + Red/Cyan Tie + Gold ID Badge
    const tieColor = accent === "#38BDF8" ? "#0EA5E9" : "#EF4444";
    const prop =
      status === "running"
        ? `<g class="crew-prop-type">
             <rect x="26" y="70" width="36" height="16" rx="4" fill="#0F172A" stroke="#38BDF8" stroke-width="1.5"/>
             <rect x="33" y="74" width="22" height="3" rx="1.5" fill="#38BDF8" opacity="0.85"/>
             <rect x="37" y="79" width="14" height="2.5" rx="1.2" fill="#A78BFA" opacity="0.85"/>
           </g>`
        : "";
    return `
      <g class="crew-outfit-work">
        <path d="M21 65 C21 55 30 52 44 52 C58 52 67 55 67 65 L69 84 C69 87 66 88 63 88 L25 88 C22 88 19 87 19 84 Z"
              fill="#1E293B" stroke="#0B1120" stroke-width="1.8"/>
        <!-- White dress shirt V -->
        <polygon points="35,53 53,53 44,74" fill="#F8FAFC"/>
        <!-- Suit lapels -->
        <polygon points="35,53 40,67 30,63" fill="#334155"/>
        <polygon points="53,53 48,67 58,63" fill="#334155"/>
        <!-- Tie -->
        <polygon points="42,56 46,56 47.5,70 44,75 40.5,70" fill="${tieColor}"/>
        <polygon points="41.5,54 46.5,54 45.5,57.5 42.5,57.5" fill="${tieColor}"/>
        <!-- Tiny gold employee badge -->
        <rect x="52" y="65" width="9" height="6" rx="1.5" fill="#FBBF24" stroke="#0F172A" stroke-width="0.9"/>
        <line x1="54" y1="68" x2="59" y2="68" stroke="#0F172A" stroke-width="1"/>
        <ellipse cx="21" cy="72" rx="5.5" ry="4.5" fill="#FDE68A" stroke="#0F172A" stroke-width="1.4" class="crew-paw-l"/>
        <ellipse cx="67" cy="72" rx="5.5" ry="4.5" fill="#FDE68A" stroke="#0F172A" stroke-width="1.4" class="crew-paw-r"/>
        ${prop}
      </g>`;
  }

  function renderEyesSvg(status, y = 37) {
    if (status === "closed") {
      return `
        <path d="M31 ${y} Q35 ${y + 3} 39 ${y}" fill="none" stroke="#1E293B" stroke-width="2.2" stroke-linecap="round"/>
        <path d="M49 ${y} Q53 ${y + 3} 57 ${y}" fill="none" stroke="#1E293B" stroke-width="2.2" stroke-linecap="round"/>`;
    }
    if (status === "done") {
      return `
        <path d="M31 ${y + 1} Q35 ${y - 4} 39 ${y + 1}" fill="none" stroke="#1E293B" stroke-width="2.4" stroke-linecap="round"/>
        <path d="M49 ${y + 1} Q53 ${y - 4} 57 ${y + 1}" fill="none" stroke="#1E293B" stroke-width="2.4" stroke-linecap="round"/>`;
    }
    return `
      <g class="crew-eyes">
        <circle cx="35" cy="${y}" r="3.4" fill="#0F172A"/>
        <circle cx="53" cy="${y}" r="3.4" fill="#0F172A"/>
        <circle cx="36.2" cy="${y - 1.2}" r="1.2" fill="#FFFFFF"/>
        <circle cx="54.2" cy="${y - 1.2}" r="1.2" fill="#FFFFFF"/>
      </g>`;
  }

  function renderHeadSvg(species, status) {
    const eyes = renderEyesSvg(status, 37);

    if (species === "cat") {
      return `
        <g class="crew-head">
          <!-- Cat ears -->
          <polygon points="22,29 25,10 38,21" fill="#FB923C" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
          <polygon points="26,25 27.5,15 35,21" fill="#FDBA74"/>
          <polygon points="66,29 63,10 50,21" fill="#FB923C" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
          <polygon points="62,25 60.5,15 53,21" fill="#FDBA74"/>
          <!-- Face -->
          <ellipse cx="44" cy="36" rx="23" ry="19.5" fill="#FDBA74" stroke="#0F172A" stroke-width="1.8"/>
          <!-- Forehead tabby stripes -->
          <path d="M44 17 L44 23 M39 18 L40 23 M49 18 L48 23" stroke="#EA580C" stroke-width="2" stroke-linecap="round"/>
          <!-- Cheeks -->
          <ellipse cx="29" cy="42" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
          <ellipse cx="59" cy="42" rx="4.5" ry="2.6" fill="#FDA4AF" opacity="0.7"/>
          ${eyes}
          <!-- Cat nose & w-mouth -->
          <polygon points="42,41 46,41 44,43.5" fill="#FB7185"/>
          <path d="M40 45 Q42 47.5 44 45 Q46 47.5 48 45" fill="none" stroke="#1E293B" stroke-width="1.7" stroke-linecap="round"/>
          <!-- Whiskers -->
          <path d="M18 39 L26 40 M18 43 L26 43 M70 39 L62 40 M70 43 L62 43" stroke="#475569" stroke-width="1.3" stroke-linecap="round"/>
        </g>`;
    }

    if (species === "fox") {
      return `
        <g class="crew-head">
          <!-- Tall fox ears -->
          <polygon points="21,29 21,7 37,20" fill="#F97316" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
          <polygon points="23,14 21.5,8 28,13" fill="#1E293B"/>
          <polygon points="67,29 67,7 51,20" fill="#F97316" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
          <polygon points="65,14 66.5,8 60,13" fill="#1E293B"/>
          <!-- Face -->
          <ellipse cx="44" cy="36" rx="23" ry="19" fill="#FB923C" stroke="#0F172A" stroke-width="1.8"/>
          <!-- White fox cheeks -->
          <path d="M22 39 Q32 34 44 43 Q56 34 66 39 Q62 54 44 55 Q26 54 22 39 Z" fill="#FFFBEB"/>
          ${eyes}
          <!-- Clever round glasses -->
          <circle cx="35" cy="37" r="6.5" fill="none" stroke="#0F172A" stroke-width="1.8"/>
          <circle cx="53" cy="37" r="6.5" fill="none" stroke="#0F172A" stroke-width="1.8"/>
          <line x1="41.5" y1="37" x2="46.5" y2="37" stroke="#0F172A" stroke-width="1.8"/>
          <!-- Nose & grin -->
          <ellipse cx="44" cy="43" rx="3" ry="2.2" fill="#0F172A"/>
          <path d="M40 47 Q44 50 48 47" fill="none" stroke="#1E293B" stroke-width="1.7" stroke-linecap="round"/>
        </g>`;
    }

    if (species === "penguin") {
      return `
        <g class="crew-head">
          <!-- Round navy head -->
          <ellipse cx="44" cy="36" rx="22.5" ry="20" fill="#1E3A5F" stroke="#0F172A" stroke-width="1.8"/>
          <!-- Cute crest tuft -->
          <path d="M42 16 Q44 10 47 16" fill="none" stroke="#38BDF8" stroke-width="2.4" stroke-linecap="round"/>
          <!-- White face heart mask -->
          <path d="M26 37 C26 26 36 24 44 30 C52 24 62 26 62 37 C62 49 54 54 44 54 C34 54 26 49 26 37 Z" fill="#F8FAFC"/>
          <ellipse cx="29" cy="42" rx="4" ry="2.5" fill="#FDA4AF" opacity="0.75"/>
          <ellipse cx="59" cy="42" rx="4" ry="2.5" fill="#FDA4AF" opacity="0.75"/>
          ${eyes}
          <!-- Golden beak -->
          <polygon points="40,42 48,42 44,47.5" fill="#F59E0B" stroke="#0F172A" stroke-width="1.3" stroke-linejoin="round"/>
        </g>`;
    }

    if (species === "owl") {
      return `
        <g class="crew-head">
          <!-- Ear tufts -->
          <polygon points="22,24 19,11 33,19" fill="#6D28D9" stroke="#0F172A" stroke-width="1.7" stroke-linejoin="round"/>
          <polygon points="66,24 69,11 55,19" fill="#6D28D9" stroke="#0F172A" stroke-width="1.7" stroke-linejoin="round"/>
          <ellipse cx="44" cy="36" rx="23" ry="19.5" fill="#8B5CF6" stroke="#0F172A" stroke-width="1.8"/>
          <!-- Owl eye discs -->
          <circle cx="35" cy="37" r="9" fill="#F5F3FF" stroke="#4C1D95" stroke-width="1.4"/>
          <circle cx="53" cy="37" r="9" fill="#F5F3FF" stroke="#4C1D95" stroke-width="1.4"/>
          ${eyes}
          <polygon points="41.5,41 46.5,41 44,46.5" fill="#FBBF24" stroke="#0F172A" stroke-width="1.2"/>
        </g>`;
    }

    if (species === "corgi") {
      return `
        <g class="crew-head">
          <!-- Big joyful corgi ears -->
          <ellipse cx="23" cy="18" rx="7" ry="12" transform="rotate(-18 23 18)" fill="#F59E0B" stroke="#0F172A" stroke-width="1.8"/>
          <ellipse cx="24" cy="19" rx="3.8" ry="7.5" transform="rotate(-18 24 19)" fill="#FDE68A"/>
          <ellipse cx="65" cy="18" rx="7" ry="12" transform="rotate(18 65 18)" fill="#F59E0B" stroke="#0F172A" stroke-width="1.8"/>
          <ellipse cx="64" cy="19" rx="3.8" ry="7.5" transform="rotate(18 64 19)" fill="#FDE68A"/>
          <ellipse cx="44" cy="37" rx="22.5" ry="18.5" fill="#F59E0B" stroke="#0F172A" stroke-width="1.8"/>
          <!-- White blaze & muzzle -->
          <path d="M40 19 L48 19 L47 34 C57 35 62 41 60 48 C56 54 32 54 28 48 C26 41 31 35 41 34 Z" fill="#FFFBEB"/>
          <ellipse cx="29" cy="43" rx="4" ry="2.4" fill="#FDA4AF" opacity="0.65"/>
          <ellipse cx="59" cy="43" rx="4" ry="2.4" fill="#FDA4AF" opacity="0.65"/>
          ${eyes}
          <ellipse cx="44" cy="42" rx="3.2" ry="2.4" fill="#0F172A"/>
          <path d="M39 46 Q44 51 49 46" fill="none" stroke="#1E293B" stroke-width="1.7" stroke-linecap="round"/>
          <path d="M42.5 48 Q44 52 45.5 48" fill="#FB7185"/>
        </g>`;
    }

    // Default: Shiba Inu (阿柴)
    return `
      <g class="crew-head">
        <!-- Shiba pointy ears -->
        <polygon points="22,28 24,10 38,20" fill="#EAB308" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
        <polygon points="26,24 27,14.5 34.5,20" fill="#FEF3C7"/>
        <polygon points="66,28 64,10 50,20" fill="#EAB308" stroke="#0F172A" stroke-width="1.8" stroke-linejoin="round"/>
        <polygon points="62,24 61,14.5 53.5,20" fill="#FEF3C7"/>
        <!-- Round fluffy Shiba face -->
        <ellipse cx="44" cy="37" rx="23.5" ry="19" fill="#F59E0B" stroke="#0F172A" stroke-width="1.8"/>
        <!-- Cream Shiba cheek & muzzle mask -->
        <path d="M22 40 C26 32 37 33 44 37 C51 33 62 32 66 40 C64 52 55 55 44 55 C33 55 24 52 22 40 Z" fill="#FEF9C3"/>
        <!-- Iconic Shiba cream dot eyebrows -->
        <ellipse cx="35" cy="30.5" rx="3.2" ry="1.8" fill="#FEF9C3"/>
        <ellipse cx="53" cy="30.5" rx="3.2" ry="1.8" fill="#FEF9C3"/>
        <!-- Blush -->
        <ellipse cx="29" cy="43" rx="4.2" ry="2.5" fill="#FDA4AF" opacity="0.65"/>
        <ellipse cx="59" cy="43" rx="4.2" ry="2.5" fill="#FDA4AF" opacity="0.65"/>
        ${eyes}
        <!-- Button nose & happy Shiba smile -->
        <ellipse cx="44" cy="42.2" rx="3.2" ry="2.3" fill="#0F172A"/>
        <path d="M39.5 46.2 Q44 50 48.5 46.2" fill="none" stroke="#1E293B" stroke-width="1.8" stroke-linecap="round"/>
      </g>`;
  }

  function renderEffectsSvg(status) {
    if (status === "running") {
      return `
        <g class="crew-fx-run">
          <circle cx="14" cy="24" r="2.8" fill="#F59E0B"/>
          <circle cx="75" cy="22" r="2.4" fill="#38BDF8"/>
          <path d="M72 34 L77 32 L74 37" stroke="#FBBF24" stroke-width="1.6" fill="none" stroke-linecap="round"/>
        </g>`;
    }
    if (status === "done") {
      return `
        <g class="crew-fx-done">
          <polygon points="15,15 16.5,19 20.5,20.5 16.5,22 15,26 13.5,22 9.5,20.5 13.5,19" fill="#34D399"/>
          <polygon points="74,12 75.2,15.2 78.4,16.4 75.2,17.6 74,20.8 72.8,17.6 69.6,16.4 72.8,15.2" fill="#FDE047"/>
        </g>`;
    }
    if (status === "closed") {
      return `
        <g class="crew-fx-zzz" fill="#94A3B8" font-family="Segoe UI, sans-serif" font-weight="700">
          <text x="64" y="20" font-size="10">z</text>
          <text x="71" y="13" font-size="13">Z</text>
        </g>`;
    }
    return "";
  }

  function renderAvatarSvg(species, style, status, size) {
    const meta = SPECIES_LIST.find((s) => s.id === species) || SPECIES_LIST[0];
    const w = size || 64;
    const h = Math.round(w * 1.05);
    const stateClass = `crew-state-${status || "idle"}`;
    return `
      <svg class="crew-svg ${stateClass}" width="${w}" height="${h}" viewBox="0 0 88 92" xmlns="http://www.w3.org/2000/svg">
        ${renderOutfitSvg(style, meta.accent, status)}
        ${renderHeadSvg(species, status)}
        ${renderEffectsSvg(status)}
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
