import React, { useEffect, useRef } from 'react';

interface Star {
  angle: number;
  radius: number;
  speed: number;
  size: number;
  color: string;
}

const STAR_COUNT = 180;
const COLORS = [
  'rgba(255,255,255,',
  'rgba(180,210,255,',
  'rgba(255,180,220,',
  'rgba(140,200,255,',
];

function createStar(): Star {
  return {
    angle: Math.random() * Math.PI * 2,
    radius: Math.random() * 0.05,
    speed: 0.3 + Math.random() * 0.5,
    size: 0.5 + Math.random() * 1.2,
    color: COLORS[Math.floor(Math.random() * COLORS.length)],
  };
}

export const WarpDriveBackground: React.FC = () => {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let animId: number;
    let stars: Star[] = [];
    let width = 0;
    let height = 0;
    let mouseX = 0;
    let mouseY = 0;

    const resize = () => {
      width = canvas.width = canvas.offsetWidth;
      height = canvas.height = canvas.offsetHeight;
      stars = Array.from({ length: STAR_COUNT }, () => createStar());
    };

    const handleMouseMove = (e: MouseEvent) => {
      mouseX = (e.clientX / window.innerWidth - 0.5) * 0.08;
      mouseY = (e.clientY / window.innerHeight - 0.5) * 0.08;
    };
    const handleTouchMove = (e: TouchEvent) => {
      const t = e.touches[0];
      mouseX = (t.clientX / window.innerWidth - 0.5) * 0.04;
      mouseY = (t.clientY / window.innerHeight - 0.5) * 0.04;
    };

    resize();

    const draw = () => {
      // deep space background
      ctx.fillStyle = 'rgba(2, 4, 18, 0.25)';
      ctx.fillRect(0, 0, width, height);

      const originX = width / 2 + mouseX * width;
      const originY = height / 2 + mouseY * height;

      for (const star of stars) {
        const prevX = originX + Math.cos(star.angle) * (star.radius * width * 0.5);
        const prevY = originY + Math.sin(star.angle) * (star.radius * height * 0.5);

        star.radius += star.speed * 0.003;
        if (star.radius > 1.5) {
          star.angle = Math.random() * Math.PI * 2;
          star.radius = Math.random() * 0.04;
          star.speed = 0.3 + Math.random() * 0.5;
        }

        const x = originX + Math.cos(star.angle) * (star.radius * width * 0.5);
        const y = originY + Math.sin(star.angle) * (star.radius * height * 0.5);

        const alpha = Math.min(1, star.radius * 1.2);

        // streak
        ctx.beginPath();
        ctx.moveTo(prevX, prevY);
        ctx.lineTo(x, y);
        ctx.strokeStyle = `${star.color}${alpha.toFixed(2)})`;
        ctx.lineWidth = star.size * alpha;
        ctx.stroke();

        // bright tip
        ctx.beginPath();
        ctx.arc(x, y, star.size * 0.6 * alpha, 0, Math.PI * 2);
        ctx.fillStyle = `${star.color}${alpha.toFixed(2)})`;
        ctx.fill();
      }

      animId = requestAnimationFrame(draw);
    };

    // Initial dark fill
    ctx.fillStyle = 'rgb(2, 4, 18)';
    ctx.fillRect(0, 0, width, height);

    draw();

    window.addEventListener('resize', resize);
    window.addEventListener('mousemove', handleMouseMove, { passive: true });
    window.addEventListener('touchmove', handleTouchMove, { passive: true });

    return () => {
      cancelAnimationFrame(animId);
      window.removeEventListener('resize', resize);
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('touchmove', handleTouchMove);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="absolute inset-0 z-0 w-full h-full"
      style={{ display: 'block' }}
    />
  );
};
