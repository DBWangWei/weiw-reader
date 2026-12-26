/**
 * Canvas v1. JSON values only across the view/host boundary. No DOM nodes,
 * filenames, file handles, SQL versions inferred from UI serials or CLI tokens.
 */
export type Json = null | boolean | string | number | readonly Json[] | { readonly [key: string]: Json };
export type Format = 'text' | 'markdown';
export type Content = Readonly<{ format: Format; text: string }>;
export type DocumentRef = Readonly<{ documentId: string; adapter: string; version: number }>;
export type Location = Readonly<{
  ref: DocumentRef;
  anchor: Exclude<Json, null>; // Only this adapter interprets the value.
  label: string;
}>;
export type RangeTarget = Readonly<{ kind: 'range'; ref: DocumentRef; anchor: Exclude<Json, null> }>;
export type DocumentTarget = Readonly<{ kind: 'document'; ref: DocumentRef }>;
export type TimeBounds = Readonly<{startMs:number; endMs:number}>;
export type TimeRange = TimeBounds & Readonly<{
  kind:'timeRange'; ref:DocumentRef; opened:number; anchor:TimeBounds;
}>;
export type Target = RangeTarget | DocumentTarget | TimeRange;
export type Selection = Content & Readonly<{
  ref: DocumentRef;
  location: Location;
  surroundings?: Readonly<{ before: string; after: string }>; // Displayed context only. Never a write grant.
  range: RangeTarget | TimeRange | null; // Text can be quotable without an exact source mapping.
}>;
export type Projection = Content & Readonly<{
  ref: DocumentRef;
  scope: 'visible' | 'document';
  granularity: 'exact' | 'block' | 'page';
}>;
export type Capabilities = Readonly<{
  formats: readonly Format[];
  targets: readonly Target['kind'][];
  saveModes: readonly ('save' | 'saveAs' | 'export' | 'sidecar')[];
}>;

/** One mounted view. Selection and location must be capturable before focus changes. */
export interface Canvas {
  readonly ref: DocumentRef;
  readonly capabilities: Capabilities;
  getSelection(): Selection | null;
  onSelectionChange(listener: (selection?: Selection) => void): () => void;
  read(scope: Projection['scope'], format: Format, signal?: AbortSignal): Promise<Projection>;
  getLocation(): Location | null;
  reveal(location: Location, options?: { flash?: boolean }): boolean | Promise<boolean>;
}

/** An answer excerpt is context. Only its original document range can be replaced. */
export type AnswerQuote = Readonly<{
  ref: DocumentRef;
  answerId: string;
  excerpt: Content;
  origin: RangeTarget | TimeRange | null;
}>;
export type Context = Selection | Projection | AnswerQuote;
export type ApprovalPolicy = 'outside' | 'always' | 'never';
export type ReadOnlyReference = Readonly<{ documentId: string; version: number }>;
export type Request = Readonly<{
  jobId: string;
  ref: DocumentRef;
  location: Location | null;
  context: Context; // Primary selection, viewport, full document or answer excerpt.
  references: readonly ReadOnlyReference[]; // Explicit, one request only. Never write targets.
  instruction: string;
}> & (
  | { readonly mode: 'ask'; readonly target: null; readonly writeAccess?: 'view' }
  | { readonly mode: 'act'; readonly target: null; readonly writeAccess: 'view' }
  | { readonly mode: 'act'; readonly target: TimeRange; readonly writeAccess: 'view' | 'annotate' }
  | { readonly mode: 'act'; readonly target: RangeTarget | DocumentTarget; readonly writeAccess: 'view' | 'annotate' | 'edit' }
  | { readonly mode: 'replace'; readonly target: RangeTarget; readonly replacement: Content }
);

/**
 * Host-side domain contract. Python implements the operations via /action and /updates.
 * One shared timeline, one primary document per job. The host owns all coordinates.
 * A frozen preview may move through verified, disjoint edits only.
 */
export type Preview = Readonly<{
  proposalId: string;
  base: DocumentRef;
  scope: 'selection' | 'nearby' | 'document';
  changes: readonly Readonly<{ location: Location; before: Content; after: Content }>[];
  warnings: readonly string[];
  requiresConfirmation: boolean;
}>;
export type Receipt = Readonly<{
  ref: DocumentRef;
  destination: 'source' | 'reflowed-pdf';
  backupVersion: number;
}>;
export type JobEvent = Readonly<{ jobId: string; ref: DocumentRef }> & (
  | { readonly status: 'queued' | 'running' }
  | { readonly status: 'answered'; readonly answer: Content }
  | { readonly status: 'preview'; readonly preview: Preview }
  | { readonly status: 'committed'; readonly receipt: Receipt }
  | { readonly status: 'failed'; readonly reason: string }
);
export interface DocumentSession {
  readonly views: readonly string[];
  readonly ref: DocumentRef;
  readonly dirty: boolean;
  saveSource(base: DocumentRef, text: string): Promise<Receipt>;
  restore(base: DocumentRef, version: number): Promise<Receipt>;
}

/** Host-local wrapper. Native snapshot/patch/byte details never travel to the model. */
export interface FormatAdapter<Snapshot, Patch> {
  decode(bytes: Uint8Array): Promise<Snapshot>;
  plan(base: Snapshot, target: Target, replacement: Content): Promise<{
    patch: Patch;
    changes: Preview['changes'];
    warnings: Preview['warnings'];
  }>;
  apply(base: Snapshot, patch: Patch): Promise<Snapshot>;
  encode(snapshot: Snapshot): Promise<Uint8Array>;
}

/** Local UI only. The user chooses a file. Changing views preserves the session. */
export interface Workspace {
  readonly policy: ApprovalPolicy;
  setPolicy(policy: ApprovalPolicy): Promise<void>;
  open(): Promise<readonly DocumentSession[]>;
  close(ref: DocumentRef, opened: number): Promise<void>; // Release this open handle, keep its history.
  submit(request: Request): Promise<void>; // Returns on acceptance, ahead of model completion.
  subscribe(listener: (event: JobEvent) => void): () => void;
  confirm(proposalId: string): Promise<Receipt>; // Persists on acceptance.
  discard(proposalId: string): Promise<void>;
  mount(session: DocumentSession, viewId: string): Promise<{
    canvas: Canvas;
    dispose(): void;
  }>;
}

/** File canvases use Unicode code points with an exclusive end, in saved source. */
export type Bounds = Readonly<{start: number; end: number}>;
export type TextRange = RangeTarget & Readonly<{anchor: Bounds; opened: number}>;
export type MarkKind = 'highlight' | 'underline' | 'strike' | 'note';
export type MarkColor = 'red' | 'yellow' | 'green' | 'blue' | 'pink' | 'purple' | 'orange';
export type MarkStyle = Readonly<{kind: MarkKind; color: MarkColor; note: string}>;
export type MediaNote = TimeBounds & Readonly<{
  id:string; kind:'note'; note:string; color:MarkColor; orphaned:boolean;
}>;
/** Seconds for user commands. Store and compare integer milliseconds in snapshots. */
export interface MediaActions {
  readonly ref: DocumentRef;
  discover(): readonly ('seek' | 'play' | 'pause' | 'note')[];
  play(): Promise<void>;
  pause(): void;
  seek(seconds:number): void;
  selectTime(startSeconds:number, endSeconds:number): TimeRange;
  clearSelection(): void;
  getSelection(): TimeRange | null;
  playSelection(): Promise<void>;
  getLocation(): Location | null;
  makeVisible(location:Location): boolean;
  read: Canvas['read'];
  listAnnotations(): MediaNote[];
  annotate(range:TimeRange, note:string, color?:MarkColor): Promise<unknown>;
  updateAnnotation(id:string, patch:Partial<Pick<MediaNote,'color'|'note'>>, revision?:string): Promise<unknown>;
  removeAnnotation(id:string, revision?:string): Promise<unknown>;
}
export interface MediaPlayerCanvas extends Canvas {
  readonly actions: MediaActions;
  stateForAgent(): Readonly<{positionMs:number; durationMs:number; paused:boolean}>;
  dispose(): void;
  sync(): void;
}

export type Annotation = Bounds & MarkStyle & Readonly<{
  id: string; quote: string; orphaned: boolean;
}>;
export interface FileCanvas extends Canvas {
  /** Locating a mark only needs visual coordinates. Masking also needs a verified text range. */
  canDisplay(bounds: Bounds, purpose?: 'locate' | 'mask'): boolean | Promise<boolean>;
  decorate(items: readonly Annotation[], hidden: readonly Bounds[], focus: Bounds | null): void;
}
/** Bound to a mount. A resolved edit means accepted for processing, possibly pending review. */
export interface CanvasActions {
  readonly ref: DocumentRef;
  range(start: number, end: number): TextRange;
  getSelection(): TextRange | null;
  getLocation(): Location | null;
  read: Canvas['read'];
  find(query: string): TextRange[];
  makeVisible(target: string | TextRange | Location): Promise<void>;
  hide(range: TextRange): Promise<void>;
  show(range: TextRange): void;
  revealNext(): void;
  clearFocus(): void;
  hiddenRanges(): TextRange[];
  listAnnotations(): Annotation[];
  highlight(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  underline(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  strikeThrough(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  annotate(range: TextRange, note: string, color?: MarkColor): Promise<void>;
  updateAnnotation(id: string, patch: Partial<MarkStyle>, revision?: string): Promise<void>;
  removeAnnotation(id: string, revision?: string): Promise<void>;
  replace(range: TextRange | 'document', text: string): Promise<void>;
  insertBefore(range: TextRange, text: string): Promise<void>;
  insertAfter(range: TextRange, text: string): Promise<void>;
  delete(range: TextRange): Promise<void>;
  move(range: TextRange, destination: number): Promise<void>;
}
declare global {
  interface Window { readonly canvasActions: CanvasActions | MediaActions | AlgorithmActions | ProgramActions | null; dolphinProgram?: DolphinProgram }
}

/** A step belongs to one immutable input run. No range or document write target. */
export type AlgorithmEvent = 'pivot'|'compare'|'swap'|'place'|'call'|'return'|'done';
export type AlgorithmOp = 'stepInto'|'stepOver'|'stepOut'|'stepBack'|'seek'|'reset'|'reverse'|'play'|'pause'|
  'speed'|'runTo'|'runToLine'|'playUntil'|'breakpoint'|'watch'|'unwatch';
export type AlgorithmState = Readonly<{
  runId:string; index:number; last:number; initial:number[]; array:number[];
  line:number; code:readonly string[]; event:AlgorithmEvent|'start'|'step'; comparisons:number; swaps:number;
  frameIndex:number; stack:{name:string;line:number;locals:Record<string,number>}[];
  selection:null|{kind:'line'|'frame'|'index';index:number};
  watches:{expression:string;value:number|boolean|null;error:string}[];
  breakpoints:number[]; speed:number; playing:boolean; direction:number;
  nextEvents:Partial<Record<AlgorithmEvent,number>>; nextLines:Record<string,number>;
}>;
export interface AlgorithmActions extends Pick<Canvas,'ref'|'getSelection'|'getLocation'|'read'> {
  discover(): readonly AlgorithmOp[];
  stateForAgent(): AlgorithmState;
  makeVisible(location:Location):boolean;
  init(seed?:number,count?:number):void;
  load(data:readonly number[]):void;
  loadFile(file:File):Promise<void>;
  selectLine(line:number):void;
  selectFrame(index:number):void;
  selectIndex(index:number):void;
  clearSelection():void;
  stepInto():void;
  stepOver():void;
  stepOut():void;
  stepBack():void;
  reset():void;
  reverse():void;
  seek(step:number):void;
  play():void;
  pause():void;
  speed(rate:0.5|1|2|4):void;
  playUntil(event:AlgorithmEvent):void;
  runTo(event:AlgorithmEvent):void;
  runToLine(line:number):void;
  breakpoint(line:number):void;
  watch(expression:string):void;
  unwatch(expression:string):void;
}
export type AlgorithmDemo = Readonly<{
  version:1;algorithm:'quicksort';input:readonly number[]|{seed:number;count:number};
  step:number;speed:number;breakpoints:readonly number[];watches:readonly string[];
}>;
export interface AlgorithmCanvas extends Canvas {
  exportDemo():AlgorithmDemo;
  readonly actions: AlgorithmActions;
  stateForAgent():AlgorithmState;
  applySuggestion(item:{op:AlgorithmOp;runId:string;origin:number;query:string;wasSet?:boolean}):void;
  dispose():void;
}

/** Implemented by the standalone program in its own document. */
export type ProgramManifest = {
  version:1; name:string;
  actions:Record<string,{label:string;query?:'text'|readonly string[]}>;
};
export type ProgramState = {runId:string;[key:string]:unknown};
export interface DolphinProgram {
  snapshot():ProgramState;
  discover():readonly string[];
  invoke(action:{op:string;query:string;runId:string;origin?:number;wasSet?:boolean}):void|Promise<void>;
  connect?():void;
  selection?():string;
  clearSelection?():void;
  suspend?():void|Promise<void>;
  theme?(id:string):void;
  exportDemo?():AlgorithmDemo;
}
/** Asynchronous, host-side proxy. A file never installs methods on the host. */
export interface ProgramActions extends Pick<Canvas,'ref'|'getSelection'|'getLocation'|'read'> {
  stateForAgent():ProgramState|null;
  discover():readonly string[];
  invoke(op:string,query?:string):Promise<unknown>;
  makeVisible(loc:Location):boolean|Promise<boolean>;
  clearSelection():Promise<void>;
}
