import { createRoot } from 'react-dom/client';
import '@/install';
import { App } from '@/app';
import './theme.css';

createRoot(document.getElementById('root')!).render(<App />);
