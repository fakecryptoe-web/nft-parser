import { NextRequest, NextResponse } from 'next/server';
async function proxy(req: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const url = new URL(`${process.env.API_INTERNAL_URL}/${path.join('/')}`);
  url.search = req.nextUrl.search;
  const response = await fetch(url, { method: req.method, headers: { 'Content-Type': 'application/json', Authorization: req.headers.get('authorization') || '' }, body: ['GET','HEAD'].includes(req.method) ? undefined : await req.text(), cache: 'no-store' });
  return new NextResponse(await response.text(), { status: response.status, headers: { 'Content-Type': 'application/json' } });
}
export { proxy as GET, proxy as POST, proxy as DELETE, proxy as PUT };
