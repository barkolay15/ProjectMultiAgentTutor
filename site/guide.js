import notes from '../agents/memory/notes.json'
export const guide = notes.map(({title,text,example}) => [title,text,example])
