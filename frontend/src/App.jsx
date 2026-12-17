import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'

export default function App() {
  const [msg, setMsg] = useState('Accessing TVA Archives...')

  useEffect(() => {
    fetch('http://localhost:8000/api/status')
      .then(r => r.json())
      .then(d => setMsg(d.message))
      .catch(() => setMsg('ERROR: Archives unreachable.'))
  }, [])

  return (
    <div className="min-h-screen flex flex-col items-center justify-center gap-6 p-6">
      <motion.h1
        initial={{ opacity: 0, y: -20 }}
        animate={{ opacity: 1, y: 0 }}
        className="font-heading text-6xl md:text-8xl text-tva-orange tracking-widest text-center"
      >
        Time Variance Authority
      </motion.h1>
      <p className="font-type text-tva-green text-center">{msg}</p>
      <div className="h-1 w-64 bg-tva-orange shadow-[0_0_20px_#E8742A]" />
    </div>
  )
}