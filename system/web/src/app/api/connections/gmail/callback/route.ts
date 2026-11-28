import { gmailCallback } from "@/lib/connections";

// Google's redirect after the Gmail consent: a top-level GET that ends in a redirect to Settings.
export const GET = gmailCallback;
