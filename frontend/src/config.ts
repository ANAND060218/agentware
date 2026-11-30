// API Configuration
// For Vercel deployment, set VITE_API_BASE in environment variables
// Defaults to relative path (same origin) for local/Docker deployment

export const API_BASE = import.meta.env.VITE_API_BASE || "";

// Helper to build API URLs
export const apiUrl = (path: string) => {
  // Remove leading slash if present to avoid double slashes
  const cleanPath = path.startsWith("/") ? path.slice(1) : path;
  return `${API_BASE}/${cleanPath}`;
};
