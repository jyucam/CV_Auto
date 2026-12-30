import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { bootToken } from './api';
import { App } from './App';
import './index.css';

const token = bootToken();
createRoot(document.getElementById('root')!).render(<StrictMode><App initialToken={token} /></StrictMode>);
