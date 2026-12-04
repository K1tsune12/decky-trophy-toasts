// Minimal i18n: English + Brazilian Portuguese, matching the other Kitsune
// plugins. Default follows Steam's UI language (Portuguese -> pt-BR, else English).

import { useEffect, useReducer } from 'react';

export type Lang = 'en' | 'pt-BR';

const en = {
  'lang.title': 'Language',
  'lang.auto': 'Automatic ({lang})',

  'app.title': 'Trophy Toasts',
  'app.enable': 'Enabled',

  'behavior.title': 'Behavior',
  'behavior.replaceNative': "Replace Steam's achievement popup",
  'behavior.replaceNativeDesc': "Hide Steam's small toast + sound and show only this one",
  'behavior.showCommon': 'Show for common achievements',
  'behavior.showCommonDesc': 'Off = only rare achievements get the big toast',
  'behavior.rareThreshold': 'Rare threshold',
  'behavior.rareThresholdDesc': 'Counts as rare below this global unlock %',
  'behavior.durationCommon': 'Common duration (seconds)',
  'behavior.durationRare': 'Rare duration (seconds)',
  'behavior.untilSound': 'Last until its sound ends',
  'behavior.untilSoundDesc': 'Stays up while its sound plays, even past the duration above or a queue cut. Off: the duration in seconds rules.',
  'behavior.width': 'Width',
  'behavior.height': 'Height',
  'behavior.heightDesc': 'Minimum card height. 0 = fits the text; higher makes the card taller, text centered and icon growing with it.',
  'behavior.offsetX': 'Horizontal offset',
  'behavior.offsetY': 'Vertical offset',
  'behavior.offsetDesc': 'Moves the toast from the center of the screen: positive = right / down. Scales with the screen, and the toast never leaves it.',
  'behavior.offsetReset': 'Reset offset',
  'behavior.stackDir': 'Where new toasts appear',
  'behavior.stackDirAuto': 'Automatic (by position)',
  'behavior.stackDirDown': 'Below the previous one',
  'behavior.stackDirUp': 'Above the previous one',
  'behavior.stackDirQueue': 'One at a time (queue)',
  'behavior.maxOnScreen': 'Most toasts on screen at once',
  'behavior.maxOnScreenDesc': 'More unlocks than this (or than fit) wait, and show as the next group once the ones on screen are gone.',
  'behavior.stackDirDesc': 'Automatic: below when the toast sits at the top of the screen, above when it sits at the bottom. Toasts never cover each other: with no room that way, the next ones wait their turn. One at a time: each waits in the same spot until the previous one is gone.',
  'behavior.testBurst': 'Test 3 at once',
  'behavior.size': 'Size over the game',
  'behavior.sizeDesc': 'Makes the whole toast bigger or smaller on screen (the preview here does not change).',
  'behavior.autoScale': 'Adapt to the screen resolution',
  'behavior.autoScaleDesc': 'Keeps the same relative size on a dock or a TV (1080p, 4K).',
  'behavior.queue': 'Seconds per toast when several unlock together',
  'behavior.queueDesc': 'When several unlocks come together, each of their toasts lasts this long (the last one too). 0 = always the full duration.',
  'behavior.multi': 'Several achievements at once',
  'behavior.multiQueue': 'One after another',
  'behavior.multiStack': 'Stacked, all on screen',
  'behavior.multiDesc': 'Stacked: they show together, one below the other (one above the other when the toast sits at the bottom). Up to 3 at a time; the rest wait their turn.',
  'behavior.showDesc': 'Show the achievement description',
  'behavior.showDescDesc': 'Adds the description under the name (up to 3 lines).',
  'toast.sampleDescCommon': 'Complete the tutorial.',
  'toast.sampleDescRare': 'Defeat the final guardian without taking any damage, on the highest difficulty.',
  'presets.ioTitle': 'Backup',
  'presets.ioDesc': 'Save your presets to a file, or load them from one.',
  'presets.export': 'Export presets',
  'presets.import': 'Import presets',
  'presets.exported': 'Saved to {file}',
  'presets.imported': '{n} preset(s) imported',
  'presets.ioError': 'Could not complete: {e}',
  'presets.errNotJson': 'That is not a .json file.',
  'presets.errOpen': 'Could not open that file.',
  'presets.errInvalid': 'That file is not a presets backup.',
  'presets.errTooBig': 'That file is too large to be a presets backup.',
  'presets.errWrite': 'Could not save the file.',
  'presets.importedNone': 'No new presets in that file (they are all here already).',
  'layout.standard': 'Standard (icon left)',
  'layout.compact': 'Compact',
  'layout.centered': 'Centered (icon on top)',
  'layout.banner': 'Banner (large)',
  'overlay.unavailable': 'The over-game overlay cannot run on this system right now, so Steam\'s own achievement toast stays on.',

  'appearance.title': 'Appearance',
  'transp.title': 'Transparency & glass',
  'transp.bg': 'Background opacity',
  'transp.bgDesc': 'Lower = more of the game shows through the card',
  'transp.card': 'Whole-card opacity',
  'transp.cardDesc': 'Fades background, text and effects together',
  'transp.glass': 'Frosted glass (blur)',
  'transp.glassDesc': 'Blurs what is behind the card: in the preview, in the Steam UI and over a running game (gamescope blurs the game behind it). Most visible with a lower background opacity.',
  'appearance.position': 'Position',
  'appearance.layout': 'Layout',
  'look.theme': 'Theme',
  'look.effect': 'Entrance effect',
  'look.accent': 'Accent color',
  'look.font': 'Font',
  'look.ambient': 'Accent bar animation',
  'look.outline': 'Outline',
  'look.particles': 'Particles',
  'look.fxColor': 'Effect color (flash + particles)',
  'look.flair': 'Extra flair',
  'fx.none': 'None',
  'fx.border': 'Solid border',
  'fx.glowline': 'Border glow — running',
  'fx.edgepulse': 'Border glow — pulsing',
  'fx.edgerainbow': 'Border glow — rainbow',
  'fx.sparkles': 'Sparkles',
  'fx.stars': 'Stars',
  'fx.confetti': 'Confetti',
  'fx.accentbar': 'Left accent bar',
  'fx.comet': 'Comet (down the bar)',
  'fx.stamp': 'Icon pop (on entrance)',
  'fx.glint': 'Diagonal shine',
  'fx.shockwave': 'Ring around icon',
  'fx.flash': 'Entrance flash',
  'fx.blooddrip': 'Blood drip',
  'fx.bloodrain': 'Blood rain',
  'fx.waterdrip': 'Water drip',
  'fx.waterrain': 'Water spray',
  'amb.flow': 'Gradient flow',
  'amb.hue': 'Color cycle (rainbow)',
  'amb.pulse': 'Glow pulse',
  'amb.flow-pulse': 'Flow + pulse',
  'amb.breathe': 'Breathe (soft)',
  'anim.slide-down': 'Slide down',
  'anim.slide-up': 'Slide up',
  'anim.slide-left': 'Slide from left',
  'anim.slide-right': 'Slide from right',
  'anim.fade': 'Fade',
  'anim.pop': 'Pop',
  'anim.bounce': 'Bounce',
  'anim.flip': 'Flip in',
  'anim.glow-in': 'Glow in',

  'accent.default': 'Theme default',

  'pos.top-center': 'Top center',
  'pos.top-left': 'Top left',
  'pos.top-right': 'Top right',
  'pos.bottom-center': 'Bottom center',
  'pos.bottom-left': 'Bottom left',
  'pos.bottom-right': 'Bottom right',
  'pos.custom': 'Custom (offset)',

  'sounds.title': 'Sounds',
  'sounds.master': 'Master volume',
  'sounds.common': 'Common unlock sound',
  'sounds.rare': 'Rare unlock sound',
  'sounds.sound': 'Sound',
  'sounds.chooseSound': 'Choose a sound',
  'sounds.customNamed': 'Custom: {file}',
  'sounds.customFile': 'Custom file…',
  'sounds.volume': 'Volume',
  'sounds.test': 'Test sound',

  'preview.title': 'Preview',
  'preview.gameNote': 'The on-screen example only appears over a running game. With no game open, use the live preview inside the Studio.',
  'preview.common': 'Test common toast',
  'preview.rare': 'Test rare toast',

  'advanced.title': 'Advanced',
  'advanced.debug': 'Debug logging',
  'advanced.debugDesc': 'Log each achievement event to the console',

  'studio.open': 'Settings & Preview',
  'studio.title': 'Trophy Toasts — Studio',
  'studio.tabLook': 'Look',
  'studio.tabPresets': 'Presets',
  'studio.tabGeneral': 'General',
  'presets.saveTitle': 'Save current style',
  'presets.saveDesc': 'Saves the look AND the sound you set up. Common/Rare save that tier only; Master saves both. Assign it to a game below to give that game its own look and sound.',
  'presets.name': 'Preset name',
  'presets.saveCommon': 'Save Common',
  'presets.saveRare': 'Save Rare',
  'presets.saveMaster': 'Save Master (both)',
  'presets.savedTitle': 'Saved presets',
  'presets.none': 'No saved presets yet.',
  'presets.apply': 'Apply',
  'presets.delete': 'Delete',
  'presets.edit': 'Edit',
  'presets.update': 'Update "{name}"',
  'presets.cancelEdit': 'Cancel editing',
  'presets.editingHint': 'Editing "{name}": its look is loaded in Personalize. Change it there (and the sound), then Update here. Games using this preset follow the change.',
  'presets.tagCommon': 'Common',
  'presets.tagRare': 'Rare',
  'presets.tagMaster': 'Master',
  'studio.replay': 'Replay',
  'studio.sndOn': 'Sound',
  'studio.sndOff': 'Muted',
  'studio.testDevice': 'Show on screen',
  'studio.presets': 'Presets',
  'studio.presetsDesc': 'Applies a ready-made look to the selected tier:',
  'studio.edit': 'Customize',
  'studio.tierCommon': 'Common',
  'studio.tierRare': 'Rare',
  'studio.perGame': 'Per-game presets',
  'studio.perGameDesc': 'Give specific games their own look and sound. Games without one use the default preset.',
  'studio.defaultPreset': 'Default preset',
  'studio.defaultPresetDesc': 'Used by every game that has no preset of its own (and by the test buttons outside a game).',
  'studio.useCustom': 'Personalize look (no preset)',
  'studio.thisGame': 'This game',
  'studio.noGame': 'Start a game to set a preset for it.',
  'studio.useDefault': 'Use the default preset',
  'studio.overrides': 'Games with a custom preset',
  'studio.remove': 'Remove',
  'studio.change': 'Change',
  'studio.back': 'Back',

  // text shown inside the toast itself
  'toast.unlocked': 'ACHIEVEMENT UNLOCKED',
  'toast.rareUnlocked': 'RARE ACHIEVEMENT UNLOCKED',
  'toast.rareBadge': 'RARE',
  'toast.rarityCommon': 'Unlocked by {pct}% of players',
  'toast.rarityRare': "You're among the {pct}% who never gave up",
  'toast.rarityRareOne': "You're among the {pct}% who never gave up",
  'toast.rarityRareTiny': "You're among the fewer than {pct}% who never gave up",
  'toast.sampleCommon': 'First Steps',
  'toast.sampleRare': "Kitsune's Blessing",
};

export type Key = keyof typeof en;

const ptBR: Record<Key, string> = {
  'lang.title': 'Idioma',
  'lang.auto': 'Automático ({lang})',

  'app.title': 'Toasts de Troféu',
  'app.enable': 'Ativado',

  'behavior.title': 'Comportamento',
  'behavior.replaceNative': 'Substituir o popup de conquista da Steam',
  'behavior.replaceNativeDesc': 'Esconde o toast pequeno + som da Steam e mostra só este',
  'behavior.showCommon': 'Mostrar para conquistas comuns',
  'behavior.showCommonDesc': 'Desligado = só conquistas raras ganham o toast grande',
  'behavior.rareThreshold': 'Limite de raridade',
  'behavior.rareThresholdDesc': 'Conta como rara abaixo deste % global de desbloqueio',
  'behavior.durationCommon': 'Duração comum (segundos)',
  'behavior.durationRare': 'Duração rara (segundos)',
  'behavior.untilSound': 'Durar até o som acabar',
  'behavior.untilSoundDesc': 'Fica na tela enquanto o som dele toca, mesmo passando da duração acima ou do corte da fila. Desligado: vale a duração em segundos.',
  'behavior.width': 'Largura',
  'behavior.height': 'Altura',
  'behavior.heightDesc': 'Altura mínima do card. 0 = do tamanho do texto; maior deixa o card mais alto, com o texto centralizado e o ícone crescendo junto.',
  'behavior.offsetX': 'Deslocamento horizontal',
  'behavior.offsetY': 'Deslocamento vertical',
  'behavior.offsetDesc': 'Move o toast a partir do centro da tela: positivo = direita / baixo. Escala com a tela, e o toast nunca sai dela.',
  'behavior.offsetReset': 'Zerar deslocamento',
  'behavior.stackDir': 'Onde as novas aparecem',
  'behavior.stackDirAuto': 'Automático (pela posição)',
  'behavior.stackDirDown': 'Abaixo da anterior',
  'behavior.stackDirUp': 'Acima da anterior',
  'behavior.stackDirQueue': 'Uma de cada vez (fila)',
  'behavior.maxOnScreen': 'Máximo de toasts na tela',
  'behavior.maxOnScreenDesc': 'Conquistas além desse número (ou do que cabe) esperam e aparecem como o próximo grupo quando as da tela somem.',
  'behavior.stackDirDesc': 'Automático: abaixo quando o toast fica no topo, acima quando fica embaixo. Um nunca cobre o outro: sem espaço para aquele lado, as próximas esperam a vez. Uma de cada vez: cada uma espera no mesmo lugar a anterior sumir.',
  'behavior.testBurst': 'Testar 3 de uma vez',
  'behavior.size': 'Tamanho sobre o jogo',
  'behavior.sizeDesc': 'Aumenta ou diminui o toast inteiro na tela (a prévia aqui não muda).',
  'behavior.autoScale': 'Adaptar à resolução da tela',
  'behavior.autoScaleDesc': 'Mantém o mesmo tamanho relativo no dock ou na TV (1080p, 4K).',
  'behavior.queue': 'Segundos por toast quando chegam várias',
  'behavior.queueDesc': 'Quando várias conquistas chegam juntas, cada toast dura esse tempo (a última também). 0 = sempre a duração completa.',
  'behavior.multi': 'Várias conquistas ao mesmo tempo',
  'behavior.multiQueue': 'Uma depois da outra',
  'behavior.multiStack': 'Empilhadas, todas na tela',
  'behavior.multiDesc': 'Empilhadas: aparecem juntas, uma embaixo da outra (uma em cima da outra quando o toast fica embaixo). Até 3 de cada vez; as outras esperam a vez.',
  'behavior.showDesc': 'Mostrar a descrição da conquista',
  'behavior.showDescDesc': 'Adiciona a descrição embaixo do nome (até 3 linhas).',
  'toast.sampleDescCommon': 'Conclua o tutorial.',
  'toast.sampleDescRare': 'Derrote o guardião final sem sofrer nenhum dano, na dificuldade mais alta.',
  'presets.ioTitle': 'Backup',
  'presets.ioDesc': 'Salve seus presets em um arquivo ou carregue de um.',
  'presets.export': 'Exportar presets',
  'presets.import': 'Importar presets',
  'presets.exported': 'Salvo em {file}',
  'presets.imported': '{n} preset(s) importado(s)',
  'presets.ioError': 'Não foi possível concluir: {e}',
  'presets.errNotJson': 'Esse arquivo não é um .json.',
  'presets.errOpen': 'Não foi possível abrir esse arquivo.',
  'presets.errInvalid': 'Esse arquivo não é um backup de presets.',
  'presets.errTooBig': 'Esse arquivo é grande demais para ser um backup de presets.',
  'presets.errWrite': 'Não foi possível salvar o arquivo.',
  'presets.importedNone': 'Nenhum preset novo nesse arquivo (todos já estão aqui).',
  'layout.standard': 'Padrão (ícone à esquerda)',
  'layout.compact': 'Compacto',
  'layout.centered': 'Centralizado (ícone em cima)',
  'layout.banner': 'Banner (grande)',
  'overlay.unavailable': 'O overlay sobre o jogo não consegue rodar neste sistema agora, então o toast de conquista do próprio Steam continua ativo.',

  'appearance.title': 'Aparência',
  'transp.title': 'Transparência & vidro',
  'transp.bg': 'Opacidade do fundo',
  'transp.bgDesc': 'Menor = o jogo aparece mais através do card',
  'transp.card': 'Opacidade do card inteiro',
  'transp.cardDesc': 'Esmaece fundo, texto e efeitos juntos',
  'transp.glass': 'Vidro fosco (blur)',
  'transp.glassDesc': 'Borra o que fica atrás do card: na prévia, na UI do Steam e por cima do jogo (o gamescope borra o jogo atrás dele). Aparece mais com a opacidade do fundo mais baixa.',
  'appearance.position': 'Posição',
  'appearance.layout': 'Layout',
  'look.theme': 'Tema',
  'look.effect': 'Efeito de entrada',
  'look.accent': 'Cor de destaque',
  'look.font': 'Fonte',
  'look.ambient': 'Animação da barra lateral',
  'look.outline': 'Contorno',
  'look.particles': 'Partículas',
  'look.fxColor': 'Cor dos efeitos (flash + partículas)',
  'look.flair': 'Efeitos extras',
  'fx.none': 'Nenhum',
  'fx.border': 'Borda sólida',
  'fx.glowline': 'Brilho na borda — percorrendo',
  'fx.edgepulse': 'Brilho na borda — pulsando',
  'fx.edgerainbow': 'Brilho na borda — arco-íris',
  'fx.sparkles': 'Brilhos',
  'fx.stars': 'Estrelas',
  'fx.confetti': 'Confete',
  'fx.accentbar': 'Barra lateral esquerda',
  'fx.comet': 'Cometa (descendo a barra)',
  'fx.stamp': 'Pop do ícone (na entrada)',
  'fx.glint': 'Brilho diagonal',
  'fx.shockwave': 'Anel ao redor do ícone',
  'fx.flash': 'Flash de entrada',
  'fx.blooddrip': 'Sangue escorrendo',
  'fx.bloodrain': 'Chuva de sangue',
  'fx.waterdrip': 'Água escorrendo',
  'fx.waterrain': 'Jato de água',
  'amb.flow': 'Gradiente em movimento',
  'amb.hue': 'Ciclo de cores (arco-íris)',
  'amb.pulse': 'Pulso de brilho',
  'amb.flow-pulse': 'Movimento + pulso',
  'amb.breathe': 'Respiração (suave)',
  'anim.slide-down': 'Deslizar de cima',
  'anim.slide-up': 'Deslizar de baixo',
  'anim.slide-left': 'Deslizar da esquerda',
  'anim.slide-right': 'Deslizar da direita',
  'anim.fade': 'Surgir (fade)',
  'anim.pop': 'Pop',
  'anim.bounce': 'Quicar',
  'anim.flip': 'Virar (flip)',
  'anim.glow-in': 'Surgir com brilho',

  'accent.default': 'Padrão do tema',

  'pos.top-center': 'Topo centro',
  'pos.top-left': 'Topo esquerda',
  'pos.top-right': 'Topo direita',
  'pos.bottom-center': 'Base centro',
  'pos.bottom-left': 'Base esquerda',
  'pos.bottom-right': 'Base direita',
  'pos.custom': 'Personalizado (deslocamento)',

  'sounds.title': 'Sons',
  'sounds.master': 'Volume geral',
  'sounds.common': 'Som de conquista comum',
  'sounds.rare': 'Som de conquista rara',
  'sounds.sound': 'Som',
  'sounds.chooseSound': 'Escolha um som',
  'sounds.customNamed': 'Personalizado: {file}',
  'sounds.customFile': 'Arquivo personalizado…',
  'sounds.volume': 'Volume',
  'sounds.test': 'Testar som',

  'preview.title': 'Prévia',
  'preview.gameNote': 'O exemplo na tela só aparece com um jogo rodando. Sem jogo aberto, use a prévia ao vivo dentro do Studio.',
  'preview.common': 'Testar toast comum',
  'preview.rare': 'Testar toast raro',

  'advanced.title': 'Avançado',
  'advanced.debug': 'Registro de depuração',
  'advanced.debugDesc': 'Registra cada evento de conquista no console',

  'studio.open': 'Configurações e Preview',
  'studio.title': 'Trophy Toasts — Studio',
  'studio.tabLook': 'Visual',
  'studio.tabPresets': 'Presets',
  'studio.tabGeneral': 'Geral',
  'presets.saveTitle': 'Salvar estilo atual',
  'presets.saveDesc': 'Salva o visual E o som que você configurou. Comum/Rara salvam só aquela tier; Master salva as duas. Atribua a um jogo abaixo pra ele ter visual e som próprios.',
  'presets.name': 'Nome do preset',
  'presets.saveCommon': 'Salvar Comum',
  'presets.saveRare': 'Salvar Rara',
  'presets.saveMaster': 'Salvar Master (as duas)',
  'presets.savedTitle': 'Presets salvos',
  'presets.none': 'Nenhum preset salvo ainda.',
  'presets.apply': 'Aplicar',
  'presets.delete': 'Apagar',
  'presets.edit': 'Editar',
  'presets.update': 'Atualizar "{name}"',
  'presets.cancelEdit': 'Cancelar edição',
  'presets.editingHint': 'Editando "{name}": o visual dele foi carregado em Personalizar. Mude lá (e o som), depois clique Atualizar aqui. Os jogos que usam esse preset acompanham a mudança.',
  'presets.tagCommon': 'Comum',
  'presets.tagRare': 'Rara',
  'presets.tagMaster': 'Master',
  'studio.replay': 'Repetir',
  'studio.sndOn': 'Som',
  'studio.sndOff': 'Mudo',
  'studio.testDevice': 'Mostrar na tela',
  'studio.presets': 'Presets',
  'studio.presetsDesc': 'Aplica um visual pronto no tier selecionado:',
  'studio.edit': 'Personalizar',
  'studio.tierCommon': 'Comum',
  'studio.tierRare': 'Rara',
  'studio.perGame': 'Presets por jogo',
  'studio.perGameDesc': 'Dê a jogos específicos visual e som próprios. Jogos sem preset usam o preset padrão.',
  'studio.defaultPreset': 'Preset padrão',
  'studio.defaultPresetDesc': 'Usado por todo jogo que não tem preset próprio (e pelos botões de teste fora de um jogo).',
  'studio.useCustom': 'Visual de Personalizar (sem preset)',
  'studio.thisGame': 'Este jogo',
  'studio.noGame': 'Abra um jogo para definir um preset para ele.',
  'studio.useDefault': 'Usar o preset padrão',
  'studio.overrides': 'Jogos com preset personalizado',
  'studio.remove': 'Remover',
  'studio.change': 'Alterar',
  'studio.back': 'Voltar',

  'toast.unlocked': 'CONQUISTA DESBLOQUEADA',
  'toast.rareUnlocked': 'CONQUISTA RARA DESBLOQUEADA',
  'toast.rareBadge': 'RARA',
  'toast.rarityCommon': 'Desbloqueada por {pct}% dos jogadores',
  'toast.rarityRare': 'Você está entre os {pct}% que não desistiram',
  'toast.rarityRareOne': 'Você está entre o {pct}% que não desistiu',
  'toast.rarityRareTiny': 'Você está entre os menos de {pct}% que não desistiram',
  'toast.sampleCommon': 'Primeiros Passos',
  'toast.sampleRare': 'Bênção da Kitsune',
};

const TABLES: Record<Lang, Record<Key, string>> = { en, 'pt-BR': ptBR };

let current: Lang = 'en';
const listeners = new Set<() => void>();

export function t(key: Key, vars?: Record<string, string | number>): string {
  let text = TABLES[current][key] ?? en[key];
  if (vars) for (const [k, v] of Object.entries(vars)) text = text.split(`{${k}}`).join(String(v));
  return text;
}

/** The rarity line under the name: the tier's own phrase, the decimal separator of
 *  the language, and Portuguese agreement (singular below 2%: "o 1,5% que não
 *  desistiu"; "menos de 0,1%" for the very rarest). */
export function rarityLine(pct: number, rare: boolean): string {
  const tiny = pct < 0.1;
  let num = (tiny ? 0.1 : pct).toFixed(1);
  if (current === 'pt-BR') num = num.replace('.', ',');
  if (!rare) return t('toast.rarityCommon', { pct: num });
  if (tiny) return t('toast.rarityRareTiny', { pct: num });
  return t(pct < 2 ? 'toast.rarityRareOne' : 'toast.rarityRare', { pct: num });
}

/** Non-reactive lookup for code outside React (e.g. the toast HTML builder). */
export function tr(key: Key, vars?: Record<string, string | number>): string {
  return t(key, vars);
}

export function currentLang(): Lang {
  return current;
}

async function steamLanguage(): Promise<Lang> {
  try {
    const lang: string = await (window as any).SteamClient.Settings.GetCurrentLanguage();
    return lang === 'brazilian' || lang === 'portuguese' ? 'pt-BR' : 'en';
  } catch {
    return 'en';
  }
}

export type LangSetting = 'auto' | Lang;
const SETTING_KEY = 'decky-achievement-toasts:lang';

export const LANGUAGE_NAMES: Record<Lang, string> = { en: 'English', 'pt-BR': 'Português (Brasil)' };

export function getLangSetting(): LangSetting {
  try {
    const v = localStorage.getItem(SETTING_KEY);
    return v === 'en' || v === 'pt-BR' ? v : 'auto';
  } catch {
    return 'auto';
  }
}

export const steamLanguageNow = steamLanguage;

async function apply(setting: LangSetting): Promise<void> {
  current = setting === 'auto' ? await steamLanguage() : setting;
  listeners.forEach((l) => l());
}

export function initLanguage(): Promise<void> {
  return apply(getLangSetting());
}

export function setLangSetting(setting: LangSetting): Promise<void> {
  try {
    if (setting === 'auto') localStorage.removeItem(SETTING_KEY);
    else localStorage.setItem(SETTING_KEY, setting);
  } catch {
    /* convenience only */
  }
  return apply(setting);
}

export function useLanguage(): Lang {
  const [, rerender] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    listeners.add(rerender);
    return () => {
      listeners.delete(rerender);
    };
  }, []);
  return current;
}
