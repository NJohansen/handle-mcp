import { Container, getContainer } from "@cloudflare/containers";

interface Env {
  HANDLE: DurableObjectNamespace<Handle>;
  MCP_KEY: string;
  HANDLE_NEMLIG_LOGIN?: string;
  HANDLE_BILKATOGO_LOGIN?: string;
  HANDLE_REMA1000_LOGIN?: string;
  HANDLE_STORES?: string;
}

export class Handle extends Container<Env> {
  defaultPort = 8080;
  sleepAfter = "15m";

  constructor(ctx: DurableObjectState<{}>, env: Env) {
    super(ctx, env);
    const pass = ["HANDLE_NEMLIG_LOGIN", "HANDLE_BILKATOGO_LOGIN", "HANDLE_REMA1000_LOGIN", "HANDLE_STORES"] as const;
    this.envVars = Object.fromEntries(pass.filter((k) => env[k]).map((k) => [k, env[k]!]));
  }
}

// Only https://<worker>/<MCP_KEY>/mcp reaches the server.
export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const prefix = `/${env.MCP_KEY}`;
    if (!env.MCP_KEY || !url.pathname.startsWith(prefix + "/")) return new Response("Not found", { status: 404 });
    url.pathname = url.pathname.slice(prefix.length);
    return getContainer(env.HANDLE).fetch(new Request(url, request));
  },
};
