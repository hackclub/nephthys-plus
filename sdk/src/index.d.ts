export interface User {
  id: number;
  slack_id: string;
  username: string | null;
}

export interface Ticket {
  id: number;
  title: string;
  status: "OPEN" | "CLOSED" | "IN_PROGRESS";
  opened_by: User | null;
  closed_by: User | null;
  assigned_to: User | null;
  reopened_by: User | null;
  team_tags: string[];
  category_tag: string | null;
  created_at: string;
  closed_at: string | null;
  message_ts: string;
  description?: string;
}

export interface Message {
  ts: string;
  /** Slack mrkdwn, as Slack stores it */
  text: string;
  /** Slack ID of the person behind the message, null for Nephthys's own messages */
  user: string | null;
  /** Name shown on bot-posted messages (e.g. "Orpheus via Site Owner") */
  name: string | null;
  /** Sent by the ticket's author, i.e. from your website */
  from_author: boolean;
  /** Sent by Nephthys itself */
  bot: boolean;
}

/** "user": from their own Slack account (key set to send as me). "bot": the bot with their name, tagging them. */
export type SentAs = "user" | "bot";

export interface Post {
  text: string;
  /** For visitors who aren't signed in: shown in Slack as "<name> via <API key owner>". Ignored otherwise. */
  name?: string;
}

export class NephthysError extends Error {
  status: number;
  code: string;
}

export class Nephthys {
  constructor(options: { url: string; apiKey?: string; hcaToken?: string; fetch?: typeof fetch });
  /** Act for a signed-in visitor: posts use their Slack name and picture, and only their tickets are visible. */
  as(hcaToken: string): Nephthys;
  createTicket(post: Post): Promise<{ ts: string; sent_as: SentAs }>;
  getTicket(ts: string): Promise<Ticket | null>;
  listMyTickets(filter?: { status?: "open" | "closed" | "in_progress" }): Promise<Ticket[]>;
  getMessages(ts: string): Promise<Message[]>;
  reply(ts: string, post: Post): Promise<{ ts: string; sent_as: SentAs }>;
  stats(): Promise<unknown>;
}

export function signTicket(ts: string, secret: string): Promise<string>;
export function openTicket(token: string, secret: string): Promise<string | null>;

export function createHandler(options: {
  url: string;
  apiKey: string;
  /** Signs visitor tokens. Defaults to the API key; set it so you can rotate keys without logging visitors out. */
  secret?: string;
  /** Return false to refuse a request (rate limits, captchas, logged-in users only, ...) */
  allow?: (req: Request) => boolean | Promise<boolean>;
  /** The visitor's Hack Club Auth access token (slack_id scope), from your own session. Nephthys checks it with HCA. */
  hcaToken?: (req: Request) => string | undefined | Promise<string | undefined>;
  fetch?: typeof fetch;
}): (req: Request) => Promise<Response>;
